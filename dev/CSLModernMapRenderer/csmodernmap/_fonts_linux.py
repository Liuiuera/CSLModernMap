"""Linux 上通过可选的 Fontconfig 查询系统字体及集合内的字面。"""
from functools import lru_cache
from pathlib import Path
import subprocess


@lru_cache(maxsize=1)
def _faces():
    fields = "%{family[0]}\t%{file}\t%{index}\t%{weight}\t%{slant}\n"
    try:
        output = subprocess.check_output(
            ["fc-list", "-f", fields], encoding="utf-8", errors="replace", timeout=5,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    result = {}
    for line in output.splitlines():
        try:
            family, filename, index, weight, slant = line.split("\t")
            path = Path(filename)
            if not family or path.suffix.lower() not in (".ttf", ".otf", ".ttc", ".otc"):
                continue
            face = (int(slant), int(weight), path, int(index))
        except ValueError:
            continue
        result.setdefault(family, []).append(face)
    return result


def families():
    return tuple(_faces())


def default_family():
    names = _faces()
    for name in ("Noto Sans CJK SC", "WenQuanYi Zen Hei", "DejaVu Sans", "Liberation Sans"):
        if name in names:
            return name
    return min(names, default="")


def match(name: str, bold: bool) -> tuple[Path, int] | None:
    variants = _faces().get(name)
    if variants:
        # Fontconfig 中 regular 和 bold 的权重分别为 80、200，优先直立字面。
        target = 200 if bold else 80
        _, _, path, index = min(variants, key=lambda f: (f[0], abs(f[1] - target), f[2], f[3]))
        return path, index
