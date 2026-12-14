"""组织标注的收集、筛选、排序和放置流程。"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Mapping

from ..cmm.model import RenderJob
from ..detail import resolve_detail_policy
from .collectors import DEFAULT_COLLECTORS, collect_labels
from .model import FilteredLabel, Label, PlacedLabel
from .placers import AnchorPlacer, LegacyBaseTextPlacer, PlaceSpace
from .registry import CollectorRegistry, PlacerRegistry
from .rules import RuleDecision, RuleTable, load_rule_table, _policy_source
from .style_resolver import resolve_with_override


class LabelPipeline:
    """按当前作业的可见性与样式筛选候选，并返回实际排版结果。"""

    def __init__(self, *, rules: RuleTable | None = None,
                 collectors: CollectorRegistry | Mapping[str, Callable] | None = None,
                 placers: PlacerRegistry | Mapping[str, Callable] | None = None) -> None:
        self.rules = rules or load_rule_table()
        self.collectors = collectors if isinstance(collectors, CollectorRegistry) else CollectorRegistry(
            collectors or DEFAULT_COLLECTORS
        )
        self.placers = placers if isinstance(placers, PlacerRegistry) else PlacerRegistry(placers or {})

    def collect(self, mapdata: Any, params: Mapping[str, Any] | None = None) -> list[Label]:
        return collect_labels(mapdata, params, self.collectors)

    def filter(self, labels: Iterable[Label], job: RenderJob, style: Any,
               detail_policy: Any = None) -> list[FilteredLabel]:
        if detail_policy is None:
            detail_policy = resolve_detail_policy(job.detail_mode,
                                                   float(job.canvas.get("zoom", 1.0)))
        level = int(getattr(detail_policy, "abstract_level", 0))
        policy_source = _policy_source(job.detail_mode)
        filtered: list[FilteredLabel] = []
        # 规则与样式只在本次作业内复用，细节范围仍逐条判断。
        decisions: dict[tuple[str, str], RuleDecision] = {}
        styles: dict[str, dict | None] = {}
        for label in labels:
            if not label.detail_min <= level <= label.detail_max:
                continue
            key = (label.type, label.visibility)
            if key not in decisions:
                decisions[key] = self.rules.evaluate(
                    label, view=job.kind, detail_level=level, policy_source=policy_source, job=job)
            decision = decisions[key]
            if not decision.allowed:
                continue
            ref = label.style_ref
            if ref not in styles:
                styles[ref] = resolve_with_override(ref, style, job.style_override)
            resolved = styles[ref]
            if resolved is None:
                continue
            if decision.style_gate == "min_zoom":
                if resolved.get("enabled", True) is False:
                    continue
                render_scale = float(job.derive_params.get(
                    "render_scale", job.canvas.get("zoom", 1.0)))
                if render_scale < float(resolved.get("min_zoom", 0.0) or 0.0):
                    continue
            filtered.append(FilteredLabel(label, resolved))
        return filtered

    @staticmethod
    def order(labels: Iterable[FilteredLabel]) -> list[FilteredLabel]:
        """先按内容优先级排序，再按稳定身份排序。"""
        return sorted(labels, key=lambda item: (-item.label.priority, item.label.id))

    @staticmethod
    def place(labels: list[FilteredLabel], *, context: Any, mapdata: Any,
              measure_text: Callable) -> tuple[PlacedLabel, ...]:
        space = PlaceSpace()
        base = [item for item in labels if item.label.collision_group == "base_text"]
        rest = [item for item in labels if item.label.collision_group != "base_text"]
        placements = []
        if base:
            placer = LegacyBaseTextPlacer(context, mapdata, measure_text)
            placements.extend(placer.place_all(base, space))
        if rest:
            anchor = AnchorPlacer()
            for item in rest:
                placed = anchor.place(item.label, space, style=item.style, context=context)
                if placed is not None:
                    placements.append(placed)
        return tuple(placements)

    def run(self, mapdata: Any, job: RenderJob, style: Any, *,
            detail_policy: Any = None, context: Any,
            measure_text: Callable) -> tuple[PlacedLabel, ...]:
        candidates = self.collect(mapdata, job.derive_params)
        filtered = self.filter(candidates, job, style, detail_policy)
        return self.place(self.order(filtered), context=context, mapdata=mapdata,
                          measure_text=measure_text)
