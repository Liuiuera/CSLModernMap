"""导出接单时固定用户映射，工作线程仍使用原有的映射解析器。"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from ..services.poi.direct_mapping import bundled_path, user_path


def freeze(path) -> bytes | None:
    source = Path(path) if path else user_path()
    if source.suffix.lower() != ".json":
        source = source.with_name("poi_direct_mapping.json")
    if source == bundled_path():
        return None
    try:
        return source.read_bytes()
    except FileNotFoundError:
        return None


@contextmanager
def materialize(content):
    # 明确指定内置表，避免任务排队后新建的用户文件被自动加载。
    if content is None:
        yield str(bundled_path())
        return
    with TemporaryDirectory(prefix="csl-export-mapping-") as folder:
        path = Path(folder) / "poi_direct_mapping.json"
        path.write_bytes(content)
        yield str(path)
