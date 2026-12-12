"""按注册顺序编排地图绘制。分块时先画连续底图，再合并矢量瓦片，最后绘制标注。"""
from __future__ import annotations

import math
import copy
import os
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Literal, Optional

import numpy as np
from PIL import Image, ImageDraw

from ._paths import writable_dir
from .i18n import tr
from .layers.base import RenderContext
from .performance import PerformanceRecorder, perf_span
from .style import Style
from .system_info import total_memory_gb

# 进度回调：(总进度, 阶段说明, 可选的 (图层名, 图层内进度))。
# 第三个参数仅供支持双进度条的调用方使用，旧的两参数回调仍然有效。
ProgressCallback = Optional[Callable[..., None]]

# 瓦片边长和扩边均按最终输出像素计，绘制时再按抗锯齿倍率放大。
TILE_SIZE = 4096
TILE_BLEED = 64
AUTO_THRESHOLD = 6144  # <= 6K 图整体渲染，内存仍可控

# 整图渲染峰值内存安全上限（字节）。关闭内存友好时，若整图路径的
# 估算峰值超过该上限，仍会自动切分块兜底，防止最大参数把内存打爆。
SAFE_FULL_IMAGE_PEAK = 2 * 1024 ** 3  # 2GB
# 整图渲染每像素估算字节数：内部画布 RGB 3B + 地形 float32 高度 4B
# + 色表 uint8 3B + 各图层中间开销/副本，保守取值。
EST_BYTES_PER_PIXEL = 24

# 磁盘画布（渲染降内存）：合并画布落到磁盘映射（OS 分页管理），
# 峰值内存从整图 W×H×3 降到瓦片级。低于该像素数时用内存画布（无额外开销）。
DISK_BACK_MIN_PIXELS = 6144 * 6144

# 普通 4K 以上输出按空间分块并交由独立进程处理；主要几何遍历是 Python 代码，线程池会受 GIL 限制并阻塞 Tk 界面。
PARALLEL_MIN_PIXELS = 4096 * 4096
# 瓦片上限 16（4×4 分块，tile 最小 1024）：worker 数对齐最大瓦片数，
# 多核机器可把 16 块瓦片全部并行，不再人为限制在 6。
MAX_PARALLEL_WORKERS = 16

_TILE_WORKER_RENDERER = None
_TILE_WORKER_STATE = None
_TILE_WORKER_BASE_SHM = None
_TILE_WORKER_BASE_ARRAY = None


_LAYER_CN_NAMES = {
    "terrain": "地形", "water": "水面", "built_area": "建成区",
    "poi_area": "POI足迹",
    "road": "道路", "railway": "铁路", "traffic": "交通",
    "building": "建筑", "po": "PO魔物", "transport": "交通线路",
    "poi": "POI图标", "label": "文字", "watermark": "水印",
    "district": "区划", "zone": "功能区", "land_use": "用地类型",
}


def _cn(name: str) -> str:
    """进度消息的本地化图层名（未知图层仍退回原名）。"""
    key = f"gui.layer.{name}"
    text = tr(key)
    return _LAYER_CN_NAMES.get(name, name) if text == key else text


def _layer_progress_cb(
    layer_name: str, idx: int, total: int,
    progress_start: float, progress_total: float,
    progress: ProgressCallback,
):
    """把图层内部进度 (frac 0~1, 阶段说明) 映射到整体进度区间。"""

    def cb(frac: float, msg: str) -> None:
        frac = min(max(frac, 0.0), 1.0)
        p = progress_start + (idx + frac) / max(total, 1) * progress_total
        _report_progress(progress, min(p, 1.0), tr(
            "gui.progress.layer_detail", layer=_cn(layer_name), msg=msg),
            (layer_name, frac))

    return cb


def _report_progress(progress, pct: float, message: str, stage=None) -> None:
    """兼容两参数回调和支持阶段进度的接收端（含 ProgressEmitter）。"""
    if progress is None:
        return
    if stage is not None and getattr(progress, "supports_stage_progress", False):
        progress(pct, message, stage)
    else:
        progress(pct, message)


def _hex_color(value: str) -> tuple:
    """#RRGGBB / #RGB → (r, g, b)；解析失败回退浅灰。"""
    c = (value or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except ValueError:
        return (246, 247, 249)


def _close_memmap(mm) -> None:
    """显式关闭 memmap 底层 mmap 并释放引用。

    numpy 的 memmap 不保证 GC 时自动关闭文件句柄（已实测：del+gc 后文件仍被
    占用），Windows 下会导致临时文件无法删除。这里直接关闭底层 mmap。
    """
    if mm is None:
        return
    try:
        base = getattr(mm, "base", None)
        if base is not None and hasattr(base, "close"):
            base.close()
    except Exception:  # noqa: BLE001
        pass


@dataclass(frozen=True)
class _TileGrid:
    columns: int
    size: int
    bleed: int
    aa: int
    internal_w: int
    internal_h: int


def _tile_worker_init(state: dict | tuple[str, int], base_shm_name: str | None,
                      base_shape: tuple | None) -> None:
    """初始化常驻分块工作进程，每个进程只接收一次地图、预处理几何和图层实例。"""
    global _TILE_WORKER_RENDERER, _TILE_WORKER_STATE
    global _TILE_WORKER_BASE_SHM, _TILE_WORKER_BASE_ARRAY

    if isinstance(state, tuple):
        # 父进程只序列化一次城市会话，子进程并行反序列化，避免每个工作进程重复遍历和管道传输。
        import pickle
        from multiprocessing.shared_memory import SharedMemory

        state_memory = SharedMemory(name=state[0])
        try:
            with state_memory.buf[:state[1]] as payload:
                state = pickle.loads(payload)
        finally:
            state_memory.close()

    renderer = Renderer(
        state["style"], width=state["width"], height=state["height"],
        rotation=state["rotation"], detail_mode=state["detail_mode"],
        render_job=state["render_job"],
    )
    renderer._layers = state["layers"]
    renderer._render_shared = state["shared"]
    renderer.transparent = state["transparent"]
    renderer._active_session = state.get("session")
    grid = state["grid"]
    state["transform"] = _build_transform(
        grid.internal_w, grid.internal_h, state["region"], rotation=renderer.rotation)
    _TILE_WORKER_RENDERER = renderer
    _TILE_WORKER_STATE = state
    if base_shm_name and base_shape:
        from multiprocessing.shared_memory import SharedMemory

        _TILE_WORKER_BASE_SHM = SharedMemory(name=base_shm_name)
        _TILE_WORKER_BASE_ARRAY = np.ndarray(
            base_shape, dtype=np.uint8,
            buffer=_TILE_WORKER_BASE_SHM.buf,
        )


def _tile_worker_render(idx: int) -> tuple:
    """渲染一个分块并返回原始像素和轻量耗时信息。"""
    renderer = _TILE_WORKER_RENDERER
    state = _TILE_WORKER_STATE
    renderer.last_stats = {}
    started = time.perf_counter()
    bounds, crop = renderer._render_tile(
        idx, state["grid"], state["transform"], _TILE_WORKER_BASE_ARRAY,
        document=state["document"], layers=state["layers"],
        region=state["region"], final_size=state["final_size"], progress=None,
    )
    return (
        idx, *bounds, crop.mode, crop.size, crop.tobytes(),
        time.perf_counter() - started, dict(renderer.last_stats),
    )


class Renderer:
    """渲染管线。"""

    def __init__(self, style: Style, width: int = 4096, height: int = 4096,
                 rotation: int = 0, detail_mode="auto", render_job=None):
        from .detail import normalize_detail_mode

        from .pixel_sizes import validate
        validate(style.data)
        self.style = style
        self.width = width
        self.height = height
        # 注册的图层渲染器（按顺序）
        self._layers: List = []
        # 最近一次渲染的各阶段耗时统计（秒）
        self.last_stats: dict = {}
        # 可选性能诊断记录器；默认关闭，不改变普通渲染输出。
        self.diagnostics: PerformanceRecorder | None = None
        self._active_performance: PerformanceRecorder | None = None
        # 分块瓦片大小（像素，0 = 自动）。GUI/CLI 可显式传入。
        self.tile_size: int = 0
        self.tile_bleed: int = TILE_BLEED
        # 0 = 按硬件自动；1 = 强制串行；>1 = 指定进程数。库级默认保持
        # 串行，避免嵌入方未使用 __main__ guard 时在 Windows 意外递归 spawn；
        # GUI/CLI 正式入口会显式启用自动并行。
        self.parallel_workers: int = 1
        # 关闭时仍允许显式分块、并行分块和超出整图内存预算时的自动分块。
        self.memory_friendly: bool = False
        # 磁盘画布（渲染降内存）：开启后超大图合并画布落到磁盘映射，
        # 峰值内存从整图 W×H×3 降到瓦片级；输出有少量磁盘 IO。
        self.disk_backing: bool = False
        self._disk_mm = None      # 当前磁盘画布的 np.memmap
        self._disk_path = None    # 当前磁盘画布临时文件路径
        # 输出旋转角度（顺时针度数，0/90/180/270）：在坐标变换层生效，
        # 所有图层（地形/道路/建筑/文字/图标）都在旋转后的坐标系里重新渲染，
        # 而非对成品图做 PIL 后处理旋转（那会让文字发虚、图标朝向错位）。
        from .export_region import output_rotation
        self.rotation = output_rotation(rotation)
        self.detail_mode = normalize_detail_mode(detail_mode)
        # 透明画布（公共交通视图等叠加场景）：画布以 RGBA 透明为底，
        # 渲染结果可直接 alpha_composite 到成品图上。与磁盘画布/底图模式互斥
        # （透明时自动跳过 disk_backing，无 full_canvas 图层时 use_base=False）。
        self.transparent: bool = False
        self._render_shared: dict = {}
        self.growth_frame = None
        # 文档会话缓存：同一文档的多次渲染（全图/特写/瓦片）共享派生服务。
        self._sessions: dict = {}
        self._active_session = None
        self.cancel_check = lambda: None
        # 现代装配入口可提供标准 CMM RenderJob；None 兼容旧版直接调用。
        self.render_job = render_job
        # 界面渐进预览不得跨进程传整张画布，也不能让预览失败中断正式渲染。
        self.preview_callback = None
        self._preview_last_at = None

    def _publish_preview(self, image, phase: str) -> None:
        callback = self.preview_callback
        if callback is None:
            return
        now = time.monotonic()
        if self._preview_last_at is not None and now - self._preview_last_at < 0.4:
            return
        self._preview_last_at = now
        try:
            # 磁盘画布通过 NumPy 写入；生成预览时只采样当前后备存储，不物化整张高分辨率图。
            mm = getattr(image, "_cslm_disk_mm", None)
            if mm is not None:
                step = max(1, math.ceil(max(image.size) / 1024))
                image = Image.fromarray(np.asarray(mm[::step, ::step]).copy())
            scale = min(1.0, 1024.0 / max(image.size))
            size = tuple(max(1, round(value * scale)) for value in image.size)
            preview = image.resize(size, Image.Resampling.BILINEAR,
                                   reducing_gap=3.0)
            callback(preview, phase)
        except Exception:
            pass

    def add_layer(self, layer) -> None:
        """注册图层渲染器（layers/ 下的实例）。"""
        self._layers.append(layer)

    def _resolve_tile(self) -> int:
        """瓦片过大会增加超采样峰值内存，过小会反复支付每个图层的固定开销。"""
        if self.tile_size > 0:
            return self.tile_size
        cap = max(1024, min(TILE_SIZE, max(self.width, self.height) // 4))
        mem_gb = total_memory_gb()
        return min(cap, 2048) if mem_gb is not None and mem_gb < 8 else cap

    def _resolve_parallel_workers(self, n_tiles: int | None = None) -> int:
        """按 CPU/内存选择保守的渲染进程数，并为 GUI 留出一个核心。"""
        if self.parallel_workers == 1:
            return 1
        if self.parallel_workers == 0 and self.tile_size == 0 and max(self.width, self.height) <= 4096:
            return 1
        if self.width * self.height < PARALLEL_MIN_PIXELS:
            return 1
        if self.parallel_workers > 1:
            wanted = self.parallel_workers
        else:
            cores = max(os.cpu_count() or 2, 2)
            mem_gb = total_memory_gb()
            # 内存档位放宽：低配保守、中配 8、高配直上 16（对齐最大瓦片数）。
            # 渲染器独立分发、玩家机器普遍 ≥16GB，无需再按 2/4/6 保守收敛。
            memory_cap = (
                4 if mem_gb is not None and mem_gb < 8 else
                8 if mem_gb is not None and mem_gb < 16 else
                MAX_PARALLEL_WORKERS
            )
            wanted = min(max(cores - 1, 1), memory_cap)
        wanted = min(max(int(wanted), 1), MAX_PARALLEL_WORKERS)
        if n_tiles is not None:
            wanted = min(wanted, max(int(n_tiles), 1))
        return wanted

    # ------------------------------------------------------------------
    # 磁盘画布（渲染降内存）：合并画布落盘，瓦片经 numpy 直写映射
    # ------------------------------------------------------------------
    def _new_disk_canvas(self, W: int, H: int, background):
        """创建磁盘映射画布，返回 (PIL Image, np.memmap, 临时路径)。

        PIL 图像与 memmap 共享读取（Image.frombuffer + memoryview），
        瓦片写入走 numpy 切片直接落到磁盘映射，由 OS 分页管理——
        大图合并阶段内存峰值 ≈ 瓦片级，而非整图 W×H×3。
        """
        import tempfile as _tf

        try:
            render_dir = writable_dir() / "cache" / "render"
            render_dir.mkdir(parents=True, exist_ok=True)
            fd, path = _tf.mkstemp(
                prefix="canvas_", suffix=".bin", dir=str(render_dir))
        except OSError:
            # 缓存目录不可写 → 回退系统临时目录
            fd, path = _tf.mkstemp(prefix="cslm_canvas_", suffix=".bin")
        os.close(fd)
        mm = np.memmap(path, dtype=np.uint8, mode="w+", shape=(H, W, 3))
        bg = (_hex_color(background) if isinstance(background, str)
              else tuple(background[:3]))
        mm[...] = bg
        img = Image.frombuffer(
            "RGB", (W, H), memoryview(mm), "raw", "RGB", 0, 1)
        # 标记盘背属性（供渲染管线物化 / 调用方清理识别）
        img._cslm_disk = True
        img._cslm_disk_mm = mm
        self._disk_mm = mm
        self._disk_path = path
        return img, mm, path

    def _drop_disk_canvas(self) -> None:
        """释放磁盘画布映射并删除临时文件（物化到内存后调用）。"""
        mm, path = self._disk_mm, self._disk_path
        self._disk_mm = None
        self._disk_path = None
        if mm is not None:
            _close_memmap(mm)
            del mm
        import gc

        gc.collect()
        if path:
            try:
                os.remove(path)
            except OSError:
                pass

    def render(
        self,
        document: Any,
        progress: ProgressCallback = None,
        region: tuple | None = None,
        final_size: int | None = None,
        aa_downsample: int = 1,
        diagnostics: PerformanceRecorder | None = None,
        session: Any = None,
    ) -> Image.Image:
        """执行渲染；只接受 :class:`MapDocument`，不再自动转换旧模型。

        ``session``：可选的 DocumentSession；未提供时按文档创建并复用
        （同一文档多次渲染共享派生缓存）。
        """
        from .cmm.model import MapDocument
        if not isinstance(document, MapDocument):
            raise TypeError(
                "Renderer.render() requires a MapDocument; "
                f"got {type(document).__name__}. Legacy MapData is no longer "
                "accepted — load via csmodernmap.cmm.load_document()."
            )
        from .map_extent import hundred_tiles_bounds
        from .export_region import document_bounds
        if region is None and hundred_tiles_bounds(document) is not None:
            region = document_bounds(document)
        from .cmm.session import DocumentSession
        if session is None or session.document is not document:
            session = self._sessions.get(id(document))
            if session is None or session.document is not document:
                session = DocumentSession(document=document)
                self._sessions = {id(document): session}
        self._active_session = session
        self._preview_last_at = None
        performance = diagnostics if diagnostics is not None else self.diagnostics
        previous = self._active_performance
        self._active_performance = performance
        try:
            with perf_span(performance, "render.total"):
                return self._render_impl(
                    document=document,
                    progress=progress,
                    region=region,
                    final_size=final_size,
                    aa_downsample=aa_downsample,
                )
        finally:
            self._active_performance = previous

    def _render_impl(
        self,
        document,
        progress: ProgressCallback = None,
        region: tuple | None = None,
        final_size: int | None = None,
        aa_downsample: int = 1,
    ) -> Image.Image:
        """按选区绘制整图或瓦片，合并、下采样后再绘制标注。"""
        aa = aa_downsample if aa_downsample and aa_downsample > 1 else 1
        workers = self._resolve_parallel_workers()
        performance = self._active_performance
        if performance is not None:
            performance.set_counter("render.width", int(self.width))
            performance.set_counter("render.height", int(self.height))
            performance.set_counter("render.layer_count", len(self._layers))
            performance.set_counter("render.parallel_workers_requested", workers)
        use_tiled = self.tile_size > 0 or workers > 1 or (
            (self.memory_friendly or self.disk_backing)
            and max(self.width, self.height) > AUTO_THRESHOLD
        )

        # 旧版 final_size 路径已按超采样尺寸构造画布。
        scale = aa if final_size is None else 1
        internal_w, internal_h = self.width * scale, self.height * scale

        # 后期图层（late=True）：如果有 AA（final_size != width
        # 或 aa_downsample > 1），最终在下采样后的尺寸画布上绘制。
        station_pois = bool(self.style.get("transports.station.enabled", False))
        early, late = [], []
        for layer in self._layers:
            if getattr(layer, "late", False) or (
                station_pois and layer.name in {"poi", "poi_transit", "poi_building"}
            ):
                late.append(layer)
            else:
                early.append(layer)

        # 全图预处理只执行一次；后续整图/瓦片/late 上下文共享结果。
        t_total = time.time()
        self.last_stats = {"disk_backing_active": False}
        prepare_started = time.perf_counter()
        self._render_shared = {"city_growth": self.growth_frame} if self.growth_frame else {}
        session = self._active_session
        if session is not None:
            # prepare 钩子需要样式参数：经会话临时字段传递（见 Layer.prepare）。
            session._prepare_style = self.style
            from .detail import resolve_detail_policy

            prepare_zoom = self._output_zoom(region, final_size)
            session._prepare_detail_policy = resolve_detail_policy(self.detail_mode, prepare_zoom)
        for layer in self._layers:
            self.cancel_check()
            if layer.supports(document):
                prepare = getattr(layer, "prepare", None)
                if callable(prepare):
                    prepare(session, self.render_job)

        self.last_stats["prepare"] = time.perf_counter() - prepare_started

        # 即使关闭内存友好，整图峰值超过安全上限时仍自动分块。
        if not use_tiled:
            est = (self.width * aa) * (self.height * aa) * EST_BYTES_PER_PIXEL
            if est > SAFE_FULL_IMAGE_PEAK:
                use_tiled = True
                self.last_stats["auto_tiled_fallback"] = True

        if not use_tiled:
            # 常规路径：一张整图渲染全部 early 图层
            image = self._render_early_onto(
                document=document,
                img_w=internal_w,
                img_h=internal_h,
                region=region,
                final_size=final_size,
                layers=early,
                progress=progress,
                progress_start=0.0,
                progress_total=len(early) / max(len(self._layers), 1),
                stats_prefix="",
                aa_downsample=aa,
            )
            # 常规 AA 已在 _render_early_onto 内完成。兼容同时指定 final_size 的旧调用。
            if aa > 1 and image.size != (self.width, self.height):
                with perf_span(performance, "render.antialias_downsample"):
                    image = image.resize((self.width, self.height), Image.LANCZOS)
        else:
            image = self._render_tiled(
                document=document,
                layers=early,
                progress=progress,
                region=region,
                final_size=final_size,
                tile_size=self._resolve_tile(),
                bleed=self.tile_bleed,
                aa_downsample=aa,
                internal_w=internal_w,
                internal_h=internal_h,
            )

        # 后期图层（文字/POI图标/铁路标注等）在合并后的结果上绘制
        result = self._render_late(
            image=image,
            document=document,
            region=region,
            final_size=final_size,
            layers=late,
            progress=progress,
            done_layers=len(early),
        )
        # 成品后处理钩子：在所有图层完成后，允许独立版式组件改变最终画布尺寸。
        # 普通图层没有该方法，因此不改变既有渲染路径。
        for layer in self._layers:
            finalize = getattr(layer, "finalize_output", None)
            if callable(finalize):
                result = finalize(result, document, session)
        self.last_stats["total"] = time.time() - t_total
        return result

    def _output_zoom(self, region, final_size) -> float:
        """线宽和细节等级以最终整图的像素密度为准，与瓦片尺寸无关。"""
        zoom = _build_transform(self.width, self.height, region, rotation=self.rotation).zoom
        return zoom * (final_size / self.width) if final_size else zoom

    def _render_context(self, image, transform, *, final_zoom, canvas_size=(0, 0)) -> RenderContext:
        x0, z0, x1, z1 = getattr(transform, "region_tile", transform.region)
        return RenderContext(
            image=image, draw=ImageDraw.Draw(image), transform=transform, style=self.style,
            world_x0=x0, world_z0=z0, world_x1=x1, world_z1=z1,
            zoom=transform.zoom, final_zoom=final_zoom,
            detail_mode=self.detail_mode, rotation=self.rotation,
            canvas_width=int(getattr(transform, "full_width", canvas_size[0])),
            canvas_height=int(getattr(transform, "full_height", canvas_size[1])),
            tile_offset_x=int(getattr(transform, "offset_x", 0)),
            tile_offset_y=int(getattr(transform, "offset_y", 0)),
            performance=self._active_performance, shared=self._render_shared,
            session=self._active_session, render_job=self.render_job,
        )

    def _render_layers(
        self, ctx: RenderContext, document, layers: list, progress: ProgressCallback,
        *, phase: Literal["base_layer", "layer", "late_layer"], stats_prefix: str = "",
        progress_start: float = 0.0, progress_total: float = 1.0, done_layers: int = 0,
        publish_preview: bool = True,
    ) -> None:
        late = phase == "late_layer"
        total = max(len(self._layers) if late else len(layers), 1)
        message_key = "gui.progress.render_base_layer" if phase == "base_layer" else "gui.progress.render_layer"

        def fraction(index: int) -> float:
            if phase == "base_layer":
                return progress_total * index / total
            return min(progress_start + index / total * progress_total, 1.0)

        for index, layer in enumerate(layers):
            self.cancel_check()
            if not layer.supports(document):
                continue
            started = time.time()
            # 后期进度沿用整图的已绘制层数；底图和瓦片按各自组内的原始下标计数。
            idx = done_layers if late else index
            if progress is not None:
                ctx.progress = _layer_progress_cb(
                    layer.name, idx, total, progress_start, progress_total, progress)
                message = tr(message_key, layer=_cn(layer.name))
                _report_progress(progress, fraction(idx), message, (layer.name, 0.0))
            with perf_span(self._active_performance, f"render.{phase}.{layer.name}"):
                layer.render(ctx, document)
            if phase == "layer" and layer.name == "road" and "road_order_report" in ctx.shared:
                self.last_stats["road_order"] = ctx.shared["road_order_report"]
            if late and layer.name == "transport":
                if "transit_layout_report" in ctx.shared:
                    self.last_stats["transit_layout"] = ctx.shared["transit_layout_report"]
                if "bus_corridor_report" in ctx.shared:
                    self.last_stats["bus_corridors"] = ctx.shared["bus_corridor_report"]
            self.last_stats[f"{stats_prefix}{layer.name}"] = time.time() - started
            if publish_preview:
                self._publish_preview(ctx.image, layer.name)
            if late:
                done_layers += 1
            if progress is not None:
                _report_progress(progress, fraction(idx + 1), message, (layer.name, 1.0))

    def _render_early_onto(
        self,
        *,
        document,
        img_w: int,
        img_h: int,
        region: tuple | None,
        final_size: int | None,
        layers: list,
        progress: ProgressCallback,
        progress_start: float,
        progress_total: float,
        stats_prefix: str,
        aa_downsample: int = 1,
        preset_transform=None,
        preset_background=None,
    ) -> Image.Image:
        """绘制整图或带扩边的瓦片，在当前画布内完成抗锯齿下采样。"""
        if (preset_transform is not None
                and any(getattr(layer, "full_canvas", False)
                        for layer in layers)):
            raise RuntimeError(
                "连续底图图层不得在瓦片画布中渲染；"
                "请先通过 _render_base_onto 完成整图底图。"
            )
        # 底图裁片由当前瓦片独占，可直接绘制，避免复制整块。
        if preset_background is not None:
            image = preset_background
        elif self.transparent:
            image = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
        else:
            image = Image.new(
                "RGB",
                (img_w, img_h),
                self.style.get("canvas.background", "#F6F7F9"),
            )
        transform = preset_transform
        if transform is None:
            transform = _build_transform(img_w, img_h, region, rotation=self.rotation)
        final_zoom = self._output_zoom(region, final_size) if final_size or aa_downsample > 1 else transform.zoom
        ctx = self._render_context(image, transform, final_zoom=final_zoom, canvas_size=image.size)
        self._render_layers(
            ctx, document, layers, progress, phase="layer", stats_prefix=stats_prefix,
            progress_start=progress_start, progress_total=progress_total,
            publish_preview=preset_transform is None,
        )
        if aa_downsample > 1:
            out_w = img_w // aa_downsample
            out_h = img_h // aa_downsample
            with perf_span(
                    self._active_performance, "render.antialias_downsample"):
                image = (image.reduce(2) if aa_downsample == 2 and image.size == (out_w * 2, out_h * 2)
                         else image.resize((out_w, out_h), Image.LANCZOS))
        return image

    # ------------------------------------------------------------------
    # 底图渲染（full_canvas 图层整图一次）：无缝地形/水面
    # ------------------------------------------------------------------
    def _render_base_onto(
        self, canvas: Image.Image, *,
        document, region, final_size, base_layers: list,
        progress: ProgressCallback, early_share: float,
    ) -> None:
        """整图一次性渲染 full_canvas 图层（地形/水面）到合并画布作为底图。

        连续场图层（等值线闭合、采样相位对齐、岛湖层级正确）必须整图渲染，
        否则瓦片化会产生接缝/碎裂；之后瓦片只画矢量图层并以底图区域为底色。
        """
        if any(not getattr(layer, "full_canvas", False)
               for layer in base_layers):
            raise RuntimeError(
                "_render_base_onto 只能接收 full_canvas 连续底图图层。"
            )
        transform = _build_transform(canvas.width, canvas.height, region, rotation=self.rotation)
        final_zoom = transform.zoom * (final_size / self.width) if final_size else transform.zoom
        ctx = self._render_context(canvas, transform, final_zoom=final_zoom)
        self._render_layers(
            ctx, document, base_layers, progress, phase="base_layer",
            stats_prefix="base_", progress_total=early_share,
        )

    @staticmethod
    def _tile_base_patch(base: Image.Image | np.ndarray, bounds: tuple, aa: int) -> Image.Image:
        """仅读取含扩边的底图区域。按整数倍复制像素，保证相邻瓦片的采样相位一致。"""
        x0, y0, x1, y1 = bounds
        box = (x0 // aa, y0 // aa, (x1 + aa - 1) // aa, (y1 + aa - 1) // aa)
        if isinstance(base, Image.Image):
            patch = base.crop(box)
            if aa == 1:
                return patch
            pixels = np.asarray(patch)
        else:
            # 工作进程中的底图位于只读共享区域。
            left, top, right, bottom = box
            pixels = base[top:bottom, left:right]
        if aa > 1:
            pixels = np.repeat(np.repeat(pixels, aa, axis=0), aa, axis=1)
            pixels = pixels[:y1-y0, :x1-x0]
        return Image.fromarray(pixels)

    def _render_tile(
        self, idx: int, grid: _TileGrid, full_transform, base: Image.Image | np.ndarray | None,
        *, document, layers, region, final_size, progress: ProgressCallback,
    ) -> tuple[tuple[int, int, int, int], Image.Image]:
        """串行与并行共用同一套瓦片边界、超采样和裁切规则。"""
        col, row = idx % grid.columns, idx // grid.columns
        x0, y0 = col * grid.size, row * grid.size
        x1, y1 = min(x0 + grid.size, self.width), min(y0 + grid.size, self.height)

        # 在整图超采样坐标中扩边，只平移变换，保持整图的比例和缩放级别。
        aa, bleed = grid.aa, grid.bleed
        left, top = max(0, x0 - bleed) * aa, max(0, y0 - bleed) * aa
        right = min(grid.internal_w, (x1 + bleed) * aa)
        bottom = min(grid.internal_h, (y1 + bleed) * aa)
        width, height = right - left, bottom - top
        transform = _build_tile_transform(
            full_transform, grid.internal_w, grid.internal_h, left, top, width, height)
        patch = self._tile_base_patch(base, (left, top, right, bottom), aa) if base is not None else None
        image = self._render_early_onto(
            document=document, img_w=width, img_h=height, region=region,
            final_size=final_size, layers=layers, progress=progress,
            progress_start=0.0, progress_total=1.0, stats_prefix=f"tile{idx}_",
            aa_downsample=aa, preset_transform=transform,
            preset_background=patch,
        )
        # 已在瓦片内部下采样，按最终像素裁去扩边。
        dx, dy = left // aa, top // aa
        return (x0, y0, x1, y1), image.crop((x0 - dx, y0 - dy, x1 - dx, y1 - dy))

    def _paste_tile(self, canvas: Image.Image, bounds: tuple, tile: Image.Image) -> None:
        if self._disk_mm is None:
            canvas.paste(tile, bounds)
        else:
            x0, y0, x1, y1 = bounds
            self._disk_mm[y0:y1, x0:x1] = np.asarray(tile)

    def _tile_session(self):
        from .cmm.session import DocumentSession
        from .preview_road_order import VERSION
        source = self._active_session
        if source is None:
            return None
        document = copy.copy(source.document)
        # 去掉宿主会话回链，避免瓦片重新序列化预览缓存。
        document.__dict__.pop("_session", None)
        session = DocumentSession(document)
        for service, params in (
                ("road_scene", {}),
                ("road_order", {"version": VERSION,
                                "accurate": bool(self.style.get("roads.accurate_intersections", True))})):
            value = source.service_cache.get(service, params)
            if value is not None:
                session.service_cache.put(service, params, value)
        return session

    def _render_tiles_parallel(
        self, *, canvas: Image.Image, document, layers: list,
        region, final_size, grid: _TileGrid,
        n_tiles: int, early_share: float, base_frac: float,
        use_base: bool, progress: ProgressCallback,
    ) -> bool:
        """在独立进程中按空间分块渲染；各进程按原图层顺序完成自己的分块，避免整图层并行合成改变边缘透明度。"""
        workers = self._resolve_parallel_workers(n_tiles)
        if workers <= 1 or not layers:
            return False

        import multiprocessing as mp
        from multiprocessing.shared_memory import SharedMemory

        # 外部守护进程调用方不能再启动子进程；保持现有分块计划并串行执行。
        if mp.current_process().daemon:
            return False

        tile_session = self._tile_session()
        state = {
            "style": self.style,
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "detail_mode": self.detail_mode,
            "render_job": self.render_job,
            "layers": layers,
            "shared": self._render_shared,
            "transparent": self.transparent,
            "document": tile_session.document if tile_session is not None else document,
            "session": tile_session,
            "region": region,
            "final_size": final_size,
            "grid": grid,
        }
        # 启动子进程前识别无法序列化的自定义图层，不为探测重复序列化大型地图。
        try:
            import pickle

            pickle.dumps(
                (self.style, layers, self.render_job),
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        except Exception:  # noqa: BLE001 - 自定义图层继续使用串行路径
            return False

        shm = None
        state_shm = None
        shm_name = None
        base_shape = None
        try:
            if use_base:
                base = np.asarray(canvas, dtype=np.uint8)
                shm = SharedMemory(create=True, size=base.nbytes)
                shared_base = np.ndarray(
                    base.shape, dtype=np.uint8, buffer=shm.buf,
                )
                shared_base[:] = base
                shm_name, base_shape = shm.name, base.shape
                del shared_base, base

            from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED

            started = time.perf_counter()
            tile_phase_start = early_share * base_frac
            _report_progress(
                progress, tile_phase_start,
                tr("gui.progress.render_tiles", n=n_tiles),
                ("tiles", 0.0),
            )
            context = mp.get_context("spawn")
            setup_started = time.perf_counter()
            self.cancel_check()
            payload = pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
            self.cancel_check()
            state_shm = SharedMemory(create=True, size=len(payload))
            state_shm.buf[:len(payload)] = payload
            state_descriptor = (state_shm.name, len(payload))
            del payload
            self.last_stats["parallel_state_setup"] = time.perf_counter() - setup_started
            merge_seconds = 0.0
            with ProcessPoolExecutor(
                max_workers=workers, mp_context=context,
                initializer=_tile_worker_init,
                initargs=(state_descriptor, shm_name, base_shape),
            ) as pool:
                # 完成的任务持有整块原始像素，合并后立即释放引用。
                pending = set()
                completed = 0
                try:
                    for idx in range(n_tiles):
                        self.cancel_check()
                        pending.add(pool.submit(_tile_worker_render, idx))
                    while pending:
                        self.cancel_check()
                        done, pending = wait(pending, timeout=0.1, return_when=FIRST_COMPLETED)
                        while done:
                            self.cancel_check()
                            (idx, px0, py0, px1, py1, mode, size, raw,
                             _worker_elapsed, tile_stats) = done.pop().result()
                            merge_started = time.perf_counter()
                            self._paste_tile(canvas, (px0, py0, px1, py1), Image.frombytes(mode, size, raw))
                            del raw
                            merge_seconds += time.perf_counter() - merge_started
                            self.last_stats.update(tile_stats)
                            completed += 1
                            self._publish_preview(canvas, "tiles")
                            pct = early_share * (
                                base_frac + (1 - base_frac)
                                * completed / n_tiles
                            )
                            _report_progress(
                                progress, pct,
                                tr("gui.progress.merge_tile", i=idx + 1,
                                   n=n_tiles, col=idx % grid.columns + 1,
                                   row=idx // grid.columns + 1),
                                ("tiles", completed / n_tiles),
                            )
                except BaseException:
                    for future in pending:
                        future.cancel()
                    raise
            self.last_stats["parallel_tiles"] = time.perf_counter() - started
            self.last_stats["parallel_merge"] = merge_seconds
            self.last_stats["parallel_workers"] = workers
            if self._active_performance is not None:
                self._active_performance.set_counter(
                    "render.parallel_workers", workers)
            return True
        finally:
            if state_shm is not None:
                state_shm.close()
                state_shm.unlink()
            if shm is not None:
                shm.close()
                try:
                    shm.unlink()
                except FileNotFoundError:
                    pass

    # ------------------------------------------------------------------
    # 分块渲染
    # ------------------------------------------------------------------
    def _render_tiled(
        self,
        *,
        document,
        layers: list,
        progress: ProgressCallback,
        region: tuple | None,
        final_size: int | None,
        tile_size: int,
        bleed: int,
        aa_downsample: int,
        internal_w: int,
        internal_h: int,
    ) -> Image.Image:
        """连续底图整图绘制一次，矢量图层按带重叠边的瓦片绘制。"""
        W, H = self.width, self.height
        cols, rows = math.ceil(W / tile_size), math.ceil(H / tile_size)
        n_tiles = cols * rows
        grid = _TileGrid(cols, tile_size, bleed, aa_downsample, internal_w, internal_h)
        if self._active_performance is not None:
            self._active_performance.add_counter("render.tiles", n_tiles)
            self._active_performance.add_counter("render.tile_columns", cols)
            self._active_performance.add_counter("render.tile_rows", rows)
        # early 图层共 len(layers) 项，整体进度占比按 [early / all] 估算
        early_share = max(len(layers), 1) / max(len(self._layers), 1)
        # full_canvas 图层（地形/建成区/水面等连续场）与矢量图层分组：
        # 底图整图渲染一次（无缝），瓦片只画矢量图层并以底图区域为底色。
        base_layers, tile_layers = [], []
        for layer in layers:
            group = base_layers if getattr(layer, "full_canvas", False) else tile_layers
            group.append(layer)
        use_base = bool(base_layers)
        if self._active_performance is not None:
            self._active_performance.set_counter(
                "render.base_layer_count", len(base_layers))
            self._active_performance.set_counter(
                "render.tile_layer_count", len(tile_layers))
        base_frac = 0.06 if use_base else 0.0

        # 最终输出画布（按 W×H = 用户目标尺寸）
        if use_base:
            # 底图模式：画布即底图（地形/水面整图渲染），瓦片在其上拼合
            canvas = Image.new(
                "RGB", (W, H), self.style.get("canvas.background", "#F6F7F9"))
            self._render_base_onto(
                canvas, document=document, region=region,
                final_size=final_size, base_layers=base_layers,
                progress=progress, early_share=early_share * base_frac,
            )
        elif self.transparent:
            # 透明画布（公共交通视图 transport 层）：不落盘、不底图
            canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        elif self.disk_backing and W * H >= DISK_BACK_MIN_PIXELS:
            # 磁盘画布：超大图合并画布落到磁盘映射，峰值内存降到瓦片级
            canvas, self._disk_mm, self._disk_path = self._new_disk_canvas(
                W, H, self.style.get("canvas.background", "#F6F7F9"))
        else:
            canvas = Image.new(
                "RGB", (W, H), self.style.get("canvas.background", "#F6F7F9")
            )

        self.last_stats["disk_backing_active"] = self._disk_mm is not None

        if self._render_tiles_parallel(
            canvas=canvas, document=document, layers=tile_layers,
            region=region, final_size=final_size, grid=grid,
            n_tiles=n_tiles, early_share=early_share,
            base_frac=base_frac, use_base=use_base, progress=progress,
        ):
            return canvas

        full_transform = _build_transform(internal_w, internal_h, region, rotation=self.rotation)
        # 连续底图保持不可变；从部分合成结果裁剪会使后续分块边缘带入已绘制的道路或图标。
        base_canvas = canvas.copy() if use_base else None
        for idx in range(n_tiles):
            self.cancel_check()
            tile_start = early_share * (base_frac + (1 - base_frac) * idx / n_tiles)
            tile_end = early_share * (base_frac + (1 - base_frac) * (idx + 1) / n_tiles)
            tile_progress = None
            if progress:

                def _cb(p: float, msg: str, stage=None, _ts=tile_start, _te=tile_end) -> None:
                    _report_progress(progress, _ts + (_te - _ts) * p, tr(
                        "gui.progress.tile_detail", i=idx + 1, n=n_tiles,
                        msg=msg), stage)

                _cb.supports_stage_progress = True
                tile_progress = _cb

            with perf_span(self._active_performance, "render.tile"):
                bounds, crop = self._render_tile(
                    idx, grid, full_transform, base_canvas, document=document,
                    layers=tile_layers, region=region, final_size=final_size,
                    progress=tile_progress,
                )
            self._paste_tile(canvas, bounds, crop)
            del crop

            self._publish_preview(canvas, "tiles")

            if progress:
                progress(
                    tile_end,
                    tr("gui.progress.merge_tile", i=idx + 1, n=n_tiles,
                       col=idx % cols + 1, row=idx // cols + 1),
                )

        return canvas

    # ------------------------------------------------------------------
    # 后期图层：在合并后的最终画布一次性绘制
    # ------------------------------------------------------------------
    def _render_late(
        self,
        *,
        image: Image.Image,
        document,
        region: tuple | None,
        final_size: int | None,
        layers: list,
        progress: ProgressCallback,
        done_layers: int,
    ) -> Image.Image:
        # 磁盘画布：无条件先物化到内存一次（必须放在"无后期图层"早退之前）。
        # Image.frombuffer 并不共享 numpy memmap 的写入（实测：写入 mm 后
        # frombuffer 图像仍是初始背景快照），若不物化，无后期图层时返回的
        # image 就是全背景空图；物化从 memmap 读回拼合结果，保证有内容。
        if getattr(image, "_cslm_disk", False):
            mm = getattr(image, "_cslm_disk_mm", None)
            if mm is not None:
                image = Image.fromarray(mm)  # 复制物化，新图不再依赖盘背
                del mm  # 先释放本地 memmap 引用，_drop 里才能删临时文件
            image._cslm_disk = False
            self._drop_disk_canvas()
        if not layers:
            return image
        result = image
        # 抗锯齿：先下采样到最终尺寸，再绘制文字层
        if final_size and final_size != self.width:
            result = image.resize((final_size, max(1, round(self.height * final_size / self.width))), Image.LANCZOS)
        f_transform = _build_transform(
            result.width, result.height, region, rotation=self.rotation
        )
        ctx = self._render_context(result, f_transform, final_zoom=f_transform.zoom)
        self._render_layers(ctx, document, layers, progress, phase="late_layer", done_layers=done_layers)
        return result


def _build_transform(
    width: int, height: int, region: tuple | None = None,
    rotation: int = 0,
):
    """构建游戏坐标 → 像素坐标的变换（返回可调用函数）。

    region 为 None 时渲染整个 17280×17280 世界；
    否则渲染游戏坐标区域 (x0, z0, x1, z1)，保持选区边界和统一像素比例。

    复刻 CSLMapView 的方向映射（反编译 + IoU 验证确认）：
    1. TranslateFromXML：u=(x+8640)*s, v=W-(z+8640)*s（Z 翻转，南在上）
    2. CSLMapView 最终输出再整体逆时针旋转 90°（PIL ROTATE_90）
       → 等价于 px=W-(z+8640)*s, py=W-(x+8640)*s
    即世界 z 轴映射到像素 x 轴（取反），世界 x 轴映射到像素 y 轴（取反）。

    rotation：输出图像额外顺时针旋转的度数（0/90/180/270）。
    旋转在像素坐标层施加（绕画布中心），所有图层经 transform 后自动跟随旋转，
    文字/图标在各自图层内按同一旋转量重新渲染，保证清晰不失真。
    """
    from .export_region import normalize_bounds, DEFAULT_WORLD, output_rotation
    x0, z0, x1, z1 = normalize_bounds(region or DEFAULT_WORLD)
    rot = output_rotation(rotation)
    pcx, pcy = width / 2.0, height / 2.0
    cx, cz = (x0 + x1) / 2.0, (z0 + z1) / 2.0
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[rot]
    span_w = abs(c) * (z1-z0) + abs(s) * (x1-x0)
    span_h = abs(s) * (z1-z0) + abs(c) * (x1-x0)
    scale = min(width / span_w, height / span_h)

    def transform(x: float, z: float):
        dx, dy = -(z-cz)*scale, -(x-cx)*scale
        return pcx + dx*c - dy*s, pcy + dx*s + dy*c

    def inverse(px, py):
        dx, dy = px-pcx, py-pcy
        return cx - (-dx*s + dy*c)/scale, cz - (dx*c + dy*s)/scale

    transform.inverse = inverse
    transform.scale = scale
    # 画布实际覆盖的世界范围（精确区域，无扩方）
    transform.region = (x0, z0, x1, z1)
    # 放大倍数 = 像素密度 / 全图 4096 基准密度。全图渲染时 = min(w,h)/4096；
    # 区域渲染时反映真实放大倍数，供图层等比放大线宽/字号/图标。
    transform.zoom = scale / (4096.0 / 17280.0)
    return transform


def _build_tile_transform(
    base_transform,
    full_w: int,
    full_h: int,
    offset_x: int,
    offset_y: int,
    tile_w: int,
    tile_h: int,
):
    """基于整图 base_transform 构造子瓦片的变换，保证 scale 与 world region 完全一致。

    base_transform 把 world → 整图像素 (0..full_w, 0..full_h)。
    子瓦片需要 world → 瓦片局部像素 (0..tile_w, 0..tile_h)，
    等价于「先整图变换，再减去 (offset_x, offset_y)」。
    scale / region / zoom 属性直接从 base 复用，保证渲染效果与整图一致。

    旋转已由 base_transform 施加，这里只平移到瓦片局部坐标。
    """
    def transform(x: float, z: float):
        px, py = base_transform(x, z)
        return px-offset_x, py-offset_y

    def inverse(px, py):
        return base_transform.inverse(px+offset_x, py+offset_y)

    transform.inverse = inverse
    transform.scale = base_transform.scale
    transform.region = base_transform.region
    transform.zoom = base_transform.zoom
    corners = [inverse(px, py) for px, py in
               ((0, 0), (tile_w, 0), (0, tile_h), (tile_w, tile_h))]
    transform.region_tile = (min(p[0] for p in corners), min(p[1] for p in corners),
                             max(p[0] for p in corners), max(p[1] for p in corners))
    transform.full_width = full_w
    transform.full_height = full_h
    transform.offset_x = offset_x
    transform.offset_y = offset_y
    return transform
