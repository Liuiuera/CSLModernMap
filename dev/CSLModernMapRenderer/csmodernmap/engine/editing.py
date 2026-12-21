"""对象检查器和主题编辑。主题历史跟随主题，视图历史只在当前文档内有效。"""
from copy import deepcopy
from dataclasses import dataclass

from .. import object_inspector as inspector
from ..fonts import FontPicker
from . import theme_pairing
from ..i18n import tr
from ..ribbon_schema import FIELDS
from ..theme_metadata import style_categories


@dataclass
class _Edit:
    scope: tuple
    before: object
    after: object
    binding: dict | None = None
    context: str = "map"
    paired: tuple = ()


_FIELD_COMMANDS = {"setField", "resetFields"}
_THUMBNAIL_COMMANDS = _FIELD_COMMANDS | {"setTextIconSettings"}
_THEME_COMMANDS = _THUMBNAIL_COMMANDS | {"commitThemeDraft", "acknowledgeThemeUpdate"}


class Editing:
    def __init__(self, backend, epoch, themes, samples):
        self.backend = backend
        self.epoch = epoch
        self.themes = themes
        self.samples = samples
        self.undo = []
        self.redo = []

    def commands(self):
        return {
            "getObjectInspector": self._inspect,
            "setField": lambda p: self._edit(p, reset=False),
            "resetFields": lambda p: self._edit(p, reset=True),
            "undoEdit": lambda p: self._replay(p, redo=False),
            "redoEdit": lambda p: self._replay(p, redo=True),
        }

    def _latest(self, stack, theme_only):
        theme = ("theme", self.backend.theme_stem)
        view = ("view", self.epoch())
        for index in reversed(range(len(stack))):
            scope = stack[index].scope
            if scope == theme or (not theme_only and scope == view):
                return index
        return None

    def can_edit(self, redo: bool, theme_only=True):
        return self._latest(self.redo if redo else self.undo, theme_only) is not None

    def _record(self, edit):
        if edit.scope[0] == "theme":
            last = self._latest(self.undo, theme_only=True)
            if last is not None and self.undo[last].after != edit.before:
                self.undo = [old for old in self.undo if old.scope != edit.scope]
        self.undo.append(edit)
        del self.undo[:-50]
        self.redo = [old for old in self.redo if old.scope != edit.scope]

    def dispatch(self, method, params, invoke):
        if method not in _THEME_COMMANDS:
            return invoke(method, params)
        commit = method == "commitThemeDraft"
        if commit and params.get("savePath") is not None:
            raise ValueError("Use exportThemeDraft to write a theme file")
        identity = self.backend.theme_stem
        before = self.backend.current_style_data()
        revision = None if identity in self.backend.user_themes else self.themes.revision(before)
        previous = self.backend.user_themes
        result = invoke(method, params)
        after = self.backend.current_style_data()
        if not (commit and params.get("new")):
            active = self.backend.theme_stem
            if identity != active and before != after:
                # 编辑预设时生成的个人主题名称应在撤销后保留。
                self.themes.preset_edit = (identity, revision, active)
                before["name"] = after["name"]
            if before != after:
                self._record(_Edit(("theme", active), before, after,
                                   paired=theme_pairing.paired_history(self.backend, previous)))
                if method in _THUMBNAIL_COMMANDS:
                    self.samples.thumbnail(active)
        if method == "acknowledgeThemeUpdate":
            # 撤销状态在记录变更后才确定。
            return {"snapshot": self.themes.snapshot()}
        if commit:
            draft = self.themes.draft(current=after)
            result.update(draft=draft, settingsRevision=draft["settingsRevision"])
        if method in _FIELD_COMMANDS and "object" in params:
            return self._inspect(params, after)
        return result

    def _options(self, context):
        return self.backend.transit_options(False) if context == "transit" else self.backend.map_transit_options()

    def _selection(self, params):
        if not self.backend.has_document:
            raise RuntimeError(tr("ui.winui_engine.dispatch.ae3f8c8a07"))
        frame = params["object"]
        if not isinstance(frame, dict):
            raise ValueError("Object selection is required")
        context = params.get("context", "map")
        return frame, context, self._options(context)

    def _inspect(self, params, data=None):
        model, _ = inspector.describe(self.backend, *self._selection(params), style_data=data)
        picker = FontPicker()
        for section in model["sections"]:
            for field in section["fields"]:
                if field["kind"] == "font":
                    field["value"] = picker.select(field["value"])
        model.update(documentEpoch=self.epoch(), canUndo=self.can_edit(False, False),
                     canRedo=self.can_edit(True, False),
                     fonts=picker.options)
        return model

    def _replay(self, params, redo):
        current = self.backend.current_style_data()
        theme_only = "object" not in params
        revision = (self.themes.revision(current) if theme_only else
                    inspector.settings_revision(self.backend, current, self._options(params.get("context", "map"))))
        if params["settingsRevision"] != revision:
            raise RuntimeError(tr("ui.winui_engine.dispatch.69d8708938"))
        source, target = (self.redo, self.undo) if redo else (self.undo, self.redo)
        index = self._latest(source, theme_only)
        if index is None:
            raise ValueError(tr("ui.winui_engine.dispatch.5f67276ac1"))
        edit = source[index]
        expected, value = (edit.before, edit.after) if redo else (edit.after, edit.before)
        if edit.binding is not None:
            options = self._options(edit.context)
            current = inspector.preference_value(self.backend, edit.binding, options)
        if current != expected:
            raise RuntimeError(tr("ui.winui_engine.dispatch.8d612deac2"))
        if edit.binding is None:
            replay = edit.paired
            if replay and not redo:
                other, before, after = replay
                replay = other, after, before
            self.backend.commit_current_theme(value, replay=replay)
            self.samples.thumbnail(self.backend.theme_stem)
        else:
            inspector.set_preference(self.backend, edit.binding, value, options)
        target.append(source.pop(index))
        return self.themes.draft() if theme_only else self._inspect(params)

    def _edit(self, params, reset):
        key = params.get("key")
        reset_keys = reset and "keys" in params and "settingsRevision" in params
        if "object" not in params and "category" not in params and not reset_keys:
            if reset or not isinstance(key, str) or key not in FIELDS:
                raise ValueError("Unknown field or reset target")
            self.backend.apply_style_override(key, params["value"])
            return {"value": self.backend.field_value(key)}

        epoch = params.get("documentEpoch")
        if type(epoch) is not int or epoch != self.epoch():
            raise RuntimeError(tr("ui.winui_engine._require_document_epoch.8e11490207"))
        data = self.backend.current_style_data()
        if "object" in params:
            frame, context, options = self._selection(params)
            model, bindings = inspector.describe(self.backend, frame, context, options, style_data=data, for_edit=True)
            if params.get("settingsRevision") != model["settingsRevision"]:
                raise RuntimeError(tr("ui.winui_engine.dispatch.80bd243ed5"))
            targets = inspector.selected_fields(model, bindings, params, reset)
            defaults = self.backend.theme_reset_defaults() if reset else None
        else:
            if params.get("settingsRevision") != self.themes.revision(data):
                raise RuntimeError(tr("ui.winui_engine.dispatch.80bd243ed5"))
            defaults = self.backend.theme_reset_defaults()
            if reset_keys:
                # 侧栏一次重置多个控件，主题只提交一次，视图偏好不写入主题。
                view = {}
                for name in params["keys"]:
                    if not isinstance(name, str) or name not in FIELDS:
                        raise ValueError("Unknown field or reset target")
                    fallback = FIELDS[name].default
                    value = self.backend.theme_default_field_value(name, fallback, style_data=defaults)
                    if self.backend.is_view_field(name):
                        view[name] = value
                    else:
                        self.backend.edit_style_field(data, name, value, default=fallback)
                self.backend.commit_current_theme(data)
                for name, value in view.items():
                    self.backend.apply_view_field(name, value)
                return {}
            category = params["category"]
            if not isinstance(category, str):
                raise ValueError("Expected a theme category")
            groups = style_categories(data, defaults, category)
            if category not in groups:
                raise ValueError("Unknown theme category")
            fields = groups[category]["fields"]
            if not reset:
                if not isinstance(key, str) or key not in fields:
                    raise ValueError("Unknown category field")
                inspector.validate(fields[key], params["value"])
            selected = fields.values() if reset else [fields[key]]
            targets = [(field, {"path": field["path"].split("."), "default": field["resetValue"]})
                       for field in selected]

        for field, binding in targets:
            if "field" in binding:
                name = binding["field"]
                value = (self.backend.theme_default_field_value(name, FIELDS[name].default, style_data=defaults)
                         if reset else params["value"])
                self.backend.edit_style_field(data, name, value)
            elif "path" in binding:
                path = binding["path"]
                value = binding["default"] if reset else params["value"]
                if reset and "resetValue" not in field:
                    value = inspector.read_path(defaults, path, value)
                if value == field["value"]:
                    continue
                if path[0] == "railway" and not data["railway"].get(path[1]):
                    from ..layers.railway_layer import railway_kind_config
                    data["railway"][path[1]] = deepcopy(railway_kind_config(data["railway"], path[1]))
                inspector.write_path(data, path, value)
            else:
                before = inspector.preference_value(self.backend, binding, options)
                value = params["value"]
                if value != before:
                    inspector.set_preference(self.backend, binding, value, options)
                    self._record(_Edit(("view", epoch), before, value, binding, context))
                return {}
        self.backend.commit_current_theme(data)
        return {}
