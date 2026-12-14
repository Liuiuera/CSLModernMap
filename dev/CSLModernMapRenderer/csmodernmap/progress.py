"""将渲染进度回调转换为进度事件。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ProgressEvent:
    """表示从工作进程传往界面的单个进度事件，包含当前阶段、阶段进度和总进度。"""

    phase: str
    phase_fraction: float | None
    overall_fraction: float
    message: str


class ProgressEmitter:
    """将渲染器旧式进度回调转换为 ProgressEvent 并转发给接收端。"""

    def __init__(
        self,
        sink: Callable[[ProgressEvent], None] | Any,
        *,
        phase: str = "render",
    ) -> None:
        self._sink = sink
        self._phase = phase
        # 保留 supports_stage_progress 供仍检查该属性的渲染代码兼容。
        self.supports_stage_progress = True

    @property
    def phase(self) -> str:
        return self._phase

    @phase.setter
    def phase(self, value: str) -> None:
        self._phase = value

    def __call__(
        self,
        pct: float,
        msg: str,
        stage: tuple[str, float] | None = None,
    ) -> None:
        """向接收端发送进度事件；stage 可携带图层名和图层内部进度。"""
        phase_frac = None
        if stage is not None:
            phase_frac = max(0.0, min(1.0, float(stage[1])))
        event = ProgressEvent(
            phase=self._phase,
            phase_fraction=phase_frac,
            overall_fraction=max(0.0, min(1.0, float(pct))),
            message=msg,
        )
        self._sink(event)


__all__ = ["ProgressEvent", "ProgressEmitter"]
