"""卫星底图成像效果；每次从无损合成图生成，不改变世界坐标。"""
import io
import math

import numpy as np
from PIL import Image, ImageFilter


PRESETS = {
    "original": {},
    "haze": {"haze": .16, "haze_variation": .15},
    "grain": {"grain": 4.5, "correlated": 3.8},
    "resolution": {"blur": .95, "sample": .58},
    "distortion": {"channel_shift": .75, "motion": 1.3, "jpeg": 70},
    "combined": {"haze": .09, "haze_variation": .08, "blur": .65,
                 "sample": .72, "grain": 2.7, "correlated": 1.7,
                 "channel_shift": .4, "motion": .65, "jpeg": 88},
}
QUALITY_LIMITS = {"smooth": 2048, "standard": 4096, "original": None}
DEFAULTS = {"preset": "original", "intensity": 100, "quality": "original"}


def filter_key(style):
    data = getattr(style, "data", style) or {}
    config = data.get("satellite", {})
    if not isinstance(config, dict):
        raise ValueError("satellite: expected an object")
    preset = config.get("preset", DEFAULTS["preset"])
    intensity = config.get("intensity", DEFAULTS["intensity"])
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("satellite.preset: unknown imaging preset")
    if type(intensity) not in (int, float) or not 0 <= intensity <= 100:
        raise ValueError("satellite.intensity: expected a number from 0 to 100")
    return ("original", 0) if preset == "original" or intensity == 0 else (preset, float(intensity))


def image_key(style):
    key = filter_key(style)
    data = getattr(style, "data", style) or {}
    quality = data.get("satellite", {}).get("quality", DEFAULTS["quality"])
    if not isinstance(quality, str) or quality not in QUALITY_LIMITS:
        raise ValueError("satellite.quality: unknown image quality")
    return (*key, quality)


def expected_size(document, style):
    """归档影像为正方形。质量档只限制最长边，滤镜不改变尺寸。"""
    edge = document._satellite_info.get("output_size")
    if edge is None:
        with Image.open(io.BytesIO(document._satellite_png)) as source:
            edge = max(source.size)
    limit = QUALITY_LIMITS[image_key(style)[2]]
    if limit is not None:
        edge = min(edge, limit)
    return edge, edge


def _shift(channel, dx, dy):
    # 补边后采样，避免色彩通道偏移在地图边缘产生黑线。
    pad = math.ceil(max(abs(dx), abs(dy))) + 2
    with Image.fromarray(np.pad(np.asarray(channel), pad, mode="edge")) as padded:
        return padded.transform(channel.size, Image.Transform.AFFINE,
                                (1, 0, pad-dx, 0, 1, pad-dy), Image.Resampling.BICUBIC)


def _distort(image, motion, shift):
    parts = []
    for index, channel in enumerate(image.split()):
        if motion:
            with _shift(channel, motion, motion*.35) as a, _shift(channel, -motion, -motion*.35) as b:
                with Image.blend(a, b, .5) as spread:
                    channel = Image.blend(channel, spread, .4)
        if shift and index != 1:
            distance = shift if index == 0 else -shift
            channel = _shift(channel, distance, distance*.3)
        parts.append(channel)
    return Image.merge("RGB", parts)


def apply_filter(source, key, bounds, progress=None):
    """返回新的图像；参数像素以 17280 米 / 4096 为基准换算。"""
    preset, intensity = key
    if preset == "original":
        return source.copy()
    amount = intensity / 100
    spec = PRESETS[preset]
    scale = source.width / (bounds[2] - bounds[0]) * (17280 / 4096)
    report = progress or (lambda _pct, _message: None)
    from .i18n import tr
    message = tr("gui.satellite.filtering")
    image = source.convert("RGB")
    if spec.get("blur"):
        image = image.filter(ImageFilter.GaussianBlur(spec["blur"]*amount*scale))
    if spec.get("sample"):
        ratio = 1 - (1-spec["sample"])*amount
        with image.resize(tuple(max(1, round(v*ratio)) for v in image.size), Image.Resampling.BOX) as small:
            image = small.resize(source.size, Image.Resampling.BILINEAR)
    report(25, message)
    if spec.get("motion") or spec.get("channel_shift"):
        image = _distort(image, spec.get("motion", 0)*amount*scale, spec.get("channel_shift", 0)*amount*scale)
    if spec.get("haze") or spec.get("grain"):
        field_rng = np.random.default_rng(6742)
        if spec.get("haze"):
            color = np.array([202,211,216], dtype=np.float32)
            with Image.fromarray(np.uint8(np.clip(128+field_rng.normal(0,30,(9,9)),0,255))) as field:
                haze = field.resize(source.size, Image.Resampling.BICUBIC)
        if spec.get("grain"):
            rng = np.random.default_rng(674)
            weights = np.array([.2126,.7152,.0722], dtype=np.float32)
            grid = field_rng.standard_normal((max(1, source.height//2), max(1, source.width//2)), dtype=np.float32)*24
            with Image.fromarray(np.uint8(np.clip(128+grid,0,255))) as field:
                correlated = field.resize(source.size, Image.Resampling.BILINEAR)
            del grid
        for top in range(0, image.height, 128):
            box = (0, top, image.width, min(top+128, image.height))
            with image.crop(box) as stripe:
                rgb = np.asarray(stripe, dtype=np.float32)
                if spec.get("haze"):
                    with haze.crop(box) as fog:
                        field = np.clip((np.asarray(fog, dtype=np.float32)-80)/96,0,1)
                    opacity = amount*(spec["haze"]+spec["haze_variation"]*field)
                    rgb = rgb*(1-opacity[...,None])+color*opacity[...,None]
                if spec.get("grain"):
                    lum = rgb @ weights
                    noise = rng.normal(0,spec["grain"],rgb.shape[:2]).astype(np.float32)
                    with correlated.crop(box) as grain:
                        noise += (np.asarray(grain,dtype=np.float32)-128)/16*spec["correlated"]
                    rgb += noise[...,None]*amount*(.75+.55*(1-lum/255))[...,None]
                with Image.fromarray(np.uint8(np.clip(np.rint(rgb),0,255))) as result:
                    image.paste(result,box[:2])
            report(30 + 50*box[3]/image.height, message)
    if spec.get("jpeg"):
        stream = io.BytesIO()
        image.save(stream, format="JPEG", quality=round(100-(100-spec["jpeg"])*amount), subsampling=2)
        with Image.open(stream) as compressed:
            image = compressed.convert("RGB")
    if source.mode == "RGBA":
        with source.getchannel("A") as alpha:
            image.putalpha(alpha)
    report(95, message)
    return image


def satellite_image(document, style=None, progress=None):
    """会话只保留当前质量与成像成品，原始合成图始终无损保留。"""
    from .satellite_image import ensure_satellite
    key = image_key(style)
    cached = document._satellite_filtered
    if cached is not None and cached[0] == key:
        return cached[1]
    png = ensure_satellite(document)
    # 替换前释放旧成品；处理失败时归档原图与已显示的预览资源仍可用。
    document._satellite_filtered = None
    if key == ("original", 0, "original"):
        return png
    with Image.open(io.BytesIO(png)) as source:
        limit = QUALITY_LIMITS[key[2]]
        if limit is not None and max(source.size) > limit:
            source.thumbnail((limit, limit), Image.Resampling.LANCZOS)
        elif key[0] == "original":
            return png
        stream = io.BytesIO()
        if key[0] == "original":
            source.save(stream, format="PNG")
        else:
            with apply_filter(source, key[:2], document._satellite_info["world_bounds_xz"], progress) as image:
                image.save(stream, format="PNG")
    result = stream.getvalue()
    document._satellite_filtered = (key, result)
    return result
