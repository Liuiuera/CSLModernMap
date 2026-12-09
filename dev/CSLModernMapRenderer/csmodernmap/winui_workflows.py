"""为 WinUI 提供不依赖 Qt 的工作流适配。"""
from __future__ import annotations

from . import i18n

import copy
import json
import uuid



WORKFLOW_FILES = {"theme": "theme-editor-choice.json", "export": "export-choice.json"}
METHODS = {"getRegionCatalog", "setRegionSelection", "getDiagnostics", "setDiagnostics",
           "renderInterchanges", "getUiMetadata", "setLanguage", "getThemePalettes",
           "getMapWorkflowChoice", "rememberMapWorkflowChoice", "resetMapWorkflowChoices"}


class WinuiWorkflows:
    def __init__(self, server):
        self.server = server

    def dispatch(self, method, params):
        backend = self.server.backend
        if method == "resetMapWorkflowChoices":
            for filename in WORKFLOW_FILES.values():
                (backend._settings_dir / filename).unlink(missing_ok=True)
            return {"reset": True}
        if method in {"getMapWorkflowChoice", "rememberMapWorkflowChoice"}:
            self.server._require_document_epoch(params)
            path = backend._settings_dir / WORKFLOW_FILES[params["workflow"]]
            if method == "getMapWorkflowChoice":
                try:
                    choice = json.loads(path.read_text(encoding="utf-8"))["useDraft"]
                except FileNotFoundError:
                    choice = None
                return {"useDraft": choice if choice is False or choice is True and params["canUseDraft"] else None}
            choice = params["useDraft"]
            if type(choice) is not bool:
                raise ValueError("Invalid map workflow choice")
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.parent / (path.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                temporary.write_text(json.dumps({"useDraft": choice}), encoding="utf-8")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
            return {"useDraft": choice}
        if method == "getRegionCatalog":
            return {**backend.region_catalog(), "district_ids": sorted(backend.district_ids or ()), "park_ids": sorted(backend.park_ids or ())}
        if method == "setRegionSelection":
            if not backend.set_region_selection(params["group"], params["ids"]):
                raise ValueError("unknown region group")
            return {"updated": True}
        if method == "getDiagnostics":
            return {"details": copy.deepcopy(backend.last_diagnostics),
                    "enabled": backend.performance_diagnostics_enabled,
                    "logDirectory": str(backend.performance_log_dir())}
        if method == "setDiagnostics":
            backend.set_performance_diagnostics(bool(params["enabled"]))
            return {"enabled": backend.performance_diagnostics_enabled}
        if method == "renderInterchanges":
            if backend.busy or self.server._export.request_id or not backend.has_document:
                return {"started": False}
            request = dict(params.get("request") or {})
            if not 1 <= int(request.get("top_count", 3)) <= 24 or not 256 <= int(request.get("tile_size", 1024)) <= 4096:
                raise ValueError(i18n.tr('ui.winui_workflows.dispatch.155590bba2'))
            if "documentEpoch" in params:
                self.server._require_document_epoch(params)
            target = str(params["target"])
            self.server._check_export_target(target)
            export = self.server._export
            export.request_id = str(params.get("requestId") or uuid.uuid4().hex)
            export.document_epoch = self.server._document_epoch
            export.context = "normal"
            export.format = "PNG"
            export.requested_target = target
            export.document = backend.document
            try:
                started = backend.render_interchanges(self.server._file_export_callbacks(), request=request, target=target)
            except Exception:
                self.server._clear_export()
                raise
            if not started:
                self.server._clear_export()
            return {"started": started}
        if method == "getThemePalettes":
            from .guir_backend import THEME_CHOICES
            from .theme_palette import theme_palette
            return {stem: theme_palette(stem) for _, stem in THEME_CHOICES}
        if method in {"setLanguage", "getUiMetadata"}:
            from . import i18n
            from csmodernmap.ui_palette import LIGHT, DARK
            from csmodernmap.command_metadata import CANONICAL_IDS, COMMANDS
            if method == "setLanguage":
                if not backend.set_language(params["language"]):
                    raise RuntimeError(i18n.tr('ui.winui_workflows.dispatch.2712805913'))
                i18n.set_lang(params["language"])
            return {"language": i18n.LANG, "languages": list(i18n.AVAILABLE_LANGS),
                    "appearancePalettes": {"light": dict(LIGHT.colors), "dark": dict(DARK.colors)},
                    "actions": CANONICAL_IDS,
                    "commands": {key: {"label": i18n.tr(value["label_key"]), "shortcut": value["shortcut"]} for key, value in COMMANDS.items()}}
        raise ValueError("unknown workflow")
