"""主题库命令、可编辑副本与预设更新说明。"""
from copy import deepcopy
import hashlib
import json
import sys
from pathlib import Path
import uuid

from .. import theme_library
from . import theme_pairing
from .theme_catalog import PRESET_LABELS, personal_name, validate_personal_name
from ..fonts import FontPicker
from ..i18n import tr
from ..ribbon_schema import FIELDS
from ..theme_contract import sanitize_theme_data, validate_theme_appearance, validate_theme_values
from ..theme_metadata import (
    SECTION_ORDER, describe_theme, field_key_for, field_kind, field_label, format_number,
    railway_type_title, ribbon_field_metadata, section_title, style_categories, validate_theme_fields,
)


def validate_theme_draft(data, baseline=None):
    data = sanitize_theme_data(data)
    validate_theme_fields(data, baseline)
    validate_theme_values(data)
    return data


def parse_theme_file(raw: bytes, *, require_section=False):
    import yaml
    from ..theme_migration import convert_theme

    try:
        data = yaml.safe_load(raw.decode("utf-8-sig"))
    except (UnicodeError, yaml.YAMLError, RecursionError) as error:
        raise ValueError(tr("gui.theme.error.file")) from error
    if not isinstance(data, dict) or require_section and not any(key in data for key in SECTION_ORDER):
        raise ValueError(tr("gui.theme.error.file"))
    try:
        data = convert_theme(data)
    except (TypeError, KeyError, AttributeError, OverflowError, RecursionError) as error:
        raise ValueError(tr("gui.theme.error.file")) from error
    # convert_theme 已校验像素尺寸，包括旧主题迁移后的结果。
    data = sanitize_theme_data(data)
    validate_theme_fields(data)
    validate_theme_appearance(data)
    return data


def merge_theme_input(baseline, edited, current):
    """只把草稿相对打开时的改动写到最新主题。列表作为整体比较。"""
    result = dict(current)
    missing = object()
    for key in baseline.keys() | edited.keys():
        old, new = baseline.get(key, missing), edited.get(key, missing)
        latest = current.get(key, missing)
        if old == new or new == latest:
            continue
        if all(isinstance(value, dict) for value in (old, new, latest)):
            result[key] = merge_theme_input(old, new, latest)
        elif latest != old:
            raise RuntimeError(tr("ui.winui_engine.dispatch.69d8708938"))
        elif new is missing:
            del result[key]
        else:
            result[key] = new
    return result


def _change_row(change):
    path = tuple(change["path"])
    section = section_title(path[0]) if path[0] in SECTION_ORDER else path[0]
    track = railway_type_title(path[1]) if len(path) > 2 and path[0] == "railway" else None
    kind = field_kind(path)
    if track:
        section = f"{section} · {track}"
        if path[-1] in ("line", "dash", "color") and isinstance(change["after"], str):
            kind = "color"
        elif path[-1] == "pattern":
            kind = "numbers"
    field = FIELDS.get(field_key_for(path))

    def label(value):
        if field and field.choices and value in field.choices:
            return field.option_label(value)
        if path == ("terrain", "elevation_mode") and isinstance(value, str):
            return tr("gui.style_editor.value." + value)
        if type(value) in (int, float):
            return format_number(value) + (" m" if path[-1].endswith("_meters") else "")
        if track and path[-1] == "pattern" and value:
            return " / ".join(map(format_number, value))
        return None

    before, after = change["before"], change["after"]
    return {"section": section, "path": path, "label": field_label(path[-1], path),
            "kind": kind, "conflict": change["conflict"], "before": before, "after": after,
            "beforeLabel": label(before), "afterLabel": label(after)}


def theme_update_notice(backend, *, include_handled=False, identity=None, current=None):
    notice = backend.pending_preset_update(identity, include_handled=include_handled, data=current)
    if not notice:
        return None
    order = {key: i for i, key in enumerate(SECTION_ORDER)}
    changes = sorted(notice["changes"], key=lambda row: order.get(row["path"][0], len(order)))
    metadata = ("theme", "name", "revision", "sourceDigest", "fromVersion", "toVersion")
    return {**{key: notice[key] for key in metadata}, "changes": [_change_row(row) for row in changes]}


class Themes:
    def __init__(self, backend, epoch, city_draft, snapshot, check_target, samples, can_edit):
        self.backend = backend
        self.epoch = epoch
        self.city_draft = city_draft
        self.snapshot = snapshot
        self.check_target = check_target
        self.samples = samples
        self.can_edit = can_edit
        self.preset_edit = None
        self.import_ticket = None

    def commands(self):
        return {
            "getThemeDraft": self.get,
            "newThemeDraft": self.new,
            "copyThemeDraft": self.copy,
            "validateThemeName": self.validate_name,
            "importThemeDraft": self.import_draft,
            "exportThemeDraft": self.export_draft,
            "describeThemeDraft": self.describe,
            "commitThemeDraft": self.commit,
            "deleteTheme": self.delete,
            "setTheme": self.select,
            "getThemeAppearance": lambda p: theme_pairing.info(self.backend),
            "setThemeAppearance": lambda p: theme_pairing.configure(self.backend, p),
            "resolveThemeAppearance": self.resolve_appearance,
            "getThemeUpdate": lambda p: {"notice": self.notice(include_handled=True, identity=p.get("theme"))},
            "acknowledgeThemeUpdate": self.acknowledge,
        }

    def notice(self, *, include_handled=False, identity=None):
        return theme_update_notice(self.backend, include_handled=include_handled, identity=identity)

    @property
    def _editor_host(self):
        return "macos" if self.backend.split_map_symbols else "winui"

    def _defaults(self, identity, raw):
        backend = self.backend
        # 未覆盖的内置主题本身就是重置基线，保留独立副本而不重读 YAML。
        if identity in backend.user_themes:
            return backend.theme_reset_defaults(identity)
        if (identity in PRESET_LABELS and identity not in getattr(backend, "style_overrides", ())
                and not getattr(backend, "theme_load_error", "")):
            return deepcopy(raw)
        return backend.theme_defaults(identity)

    def snapshot_fields(self, style):
        backend = self.backend
        # 自动通知失败不能阻塞图库。手动查询仍向调用者报告错误。
        try:
            notice = theme_update_notice(backend, current=style)
        except (OSError, ValueError, TypeError, LookupError, AttributeError) as error:
            print(f"Theme preset update check failed for {backend.theme_stem}: {error}", file=sys.stderr)
            notice = None
        picker = FontPicker()
        fields = {key: backend.field_value(key, field.default, style_data=style)
                  for key, field in FIELDS.items()}
        picker.fields(fields)
        result = {
            "theme": backend.theme_stem, "themes": backend.theme_choices(),
            "themeRevision": self.revision(style),
            "themeAppearanceTitle": tr("gui.theme.pair.title"),
            "themePairingTitle": tr("gui.theme.pair.partner") if theme_pairing.choice_needed(backend) else "",
            "themeGroupLabels": {key: tr("gui.theme.pair." + key) for key in ("light", "dark")} | {"personal": tr("gui.theme.personal")},
            "themeLoadError": backend.theme_load_error, "themeUpdate": notice,
            "fields": fields, "fonts": picker.options,
            "fieldSchema": {key: ribbon_field_metadata(style, key) for key in FIELDS},
        }
        if self._editor_host == "winui":
            categories = style_categories(style, self._defaults(backend.theme_stem, style), host="winui") if style else {}
            for group in categories.values():
                for field in group["fields"].values():
                    if field["kind"] == "font":
                        field["value"] = picker.select(field["value"])
                        field["resetValue"] = picker.select(field["resetValue"])
            result.update(styleCategories=categories, canUndoTheme=self.can_edit(False), canRedoTheme=self.can_edit(True))
        return result

    def acknowledge(self, params):
        apply = params["apply"]
        if type(apply) is not bool:
            raise ValueError("apply must be a boolean")
        self.backend.acknowledge_theme_update(apply, str(params["theme"]), str(params["revision"]),
                                              str(params["sourceDigest"]))
        return {}

    def revision(self, current=None):
        backend = self.backend
        state = {"theme": backend.theme_stem, "themes": backend._saved_theme_records(),
                 "data": backend.current_style_data() if current is None else current}
        return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()

    def draft(self, *, data=None, base_id=None, theme_id=None, current=None):
        backend = self.backend
        choices = backend.theme_choices()
        if theme_id is not None and not any(choice["id"] == theme_id for choice in choices):
            raise ValueError("Unknown theme")
        identity = theme_id or backend.theme_stem
        record = backend.user_themes.get(identity)
        if current is None:
            current = backend.current_style_data()
        new = data is not None
        if new:
            saved = sanitize_theme_data(backend.theme_data(identity))
            defaults = backend.theme_defaults(base_id) if base_id else None
        else:
            raw = current if identity == backend.theme_stem else backend.theme_data(identity)
            data = saved = sanitize_theme_data(raw)
            base_id = self.backend.theme_preset_origin(identity) if record else identity
            defaults = self._defaults(identity, raw)
        defaults = sanitize_theme_data(defaults) if defaults is not None else data
        picker = FontPicker()
        picker.apply(data)
        if saved is not data:
            picker.apply(saved)
        if defaults is not data:
            picker.apply(defaults)
        result = {
            "theme": identity, "data": data, "defaults": defaults, "savedData": saved, "fonts": picker.options,
            "baseTheme": base_id, "isNew": new, "isBuiltin": not new and record is None,
            "suggestedName": personal_name(backend, backend.theme_display()),
            "themes": choices,
            "documentEpoch": self.epoch(), "settingsRevision": self.revision(current),
            "fields": describe_theme(data, host=self._editor_host),
            "scenes": {"__basic__": "overall", "canvas": "overall", "satellite": "satellite",
                       "forest": "forest", "district": "zones", "zone": "zones",
                       "poi_icons": "buildings", "labels": "roads", "built_area": "built_area",
                       "watermark": "overall"},
        }
        if self._editor_host == "macos":
            sections = ["__basic__", *(key for key in SECTION_ORDER if key in data)]
            names = {key: section_title(key) for key, value in data.items() if isinstance(value, dict)}
            sections.extend(key for key in names if key not in SECTION_ORDER)
            result.update(sections=sections, sectionNames=names)
        else:
            partner = ""
            needs_choice = False
            if not new and identity == backend.theme_stem:
                pair = theme_pairing.appearance_pair(backend, identity)
                if pair:
                    other = pair[0] if identity == pair[1] else pair[1]
                    partner = next((choice["name"] for choice in choices if choice["id"] == other), "")
                elif record:
                    pairs = theme_pairing.preferences(backend._settings["values"])["pairs"]
                    match = theme_pairing.unpaired_match(backend, pairs, identity)
                    if match:
                        _, _, candidates = match
                        if len(candidates) == 1:
                            partner = backend.user_themes[candidates[0]]["name"]
                        needs_choice = len(candidates) > 1
            result.update(themeAppearanceTitle=tr("gui.theme.pair.title"),
                          themePairingTitle=tr("gui.theme.pair.partner") if partner or needs_choice else "",
                          themePairingPartner=partner,
                          styleCategories=style_categories(data, defaults, host="winui"),
                          canUndo=self.can_edit(False), canRedo=self.can_edit(True))
        return result

    def get(self, params):
        self.backend.reset_style_preview_regions()
        return self.draft(theme_id=params.get("theme", self.backend.theme_stem))

    def new(self, params):
        base = params.get("baseTheme")
        if base not in PRESET_LABELS:
            raise ValueError("Unknown base theme")
        raw = self.backend.theme_data(base)
        data = sanitize_theme_data(raw)
        data["name"] = self.backend.suggest_theme_name(tr("gui.theme.personal"))
        return self.draft(data=data, base_id=base)

    def copy(self, params):
        backend = self.backend
        current = backend.current_style_data()
        data = validate_theme_draft(params["data"], current)
        record = backend.user_themes.get(backend.theme_stem)
        base = params.get("baseTheme", record["base"] if record else backend.theme_stem)
        data["name"] = backend.suggest_theme_name(str(data.get("name", "")) + " · " + tr("gui.theme.copy"))
        return self.draft(data=data, base_id=base, current=current)

    def validate_name(self, params):
        return {"name": validate_personal_name(self.backend, params["name"], params.get("theme"))}

    def describe(self, params):
        data = validate_theme_draft(params["data"], self.backend.current_style_data())
        picker = FontPicker()
        picker.apply(data)
        result = {"data": data, "fields": describe_theme(data, host=self._editor_host), "fonts": picker.options}
        if self._editor_host == "winui":
            defaults = picker.apply(deepcopy(self.backend.theme_reset_defaults()))
            result["styleCategories"] = style_categories(data, defaults, host="winui")
        return result

    def export_draft(self, params):
        data = validate_theme_draft(params["data"], self.backend.current_style_data())
        data["name"] = theme_library.validate_name(data.get("name"))
        self.check_target(params["path"])
        theme_library.export_file(str(params["path"]), data)
        return {"exported": True}

    def import_draft(self, params):
        path = Path(params["path"]).resolve()
        if path.suffix.lower() not in {".yaml", ".yml"}:
            raise ValueError(tr("gui.theme.error.file"))
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        existing = self.backend.imported_theme(str(path), digest)
        if existing is not None:
            saved = self.backend.theme_data(existing)
            data = sanitize_theme_data(saved)
        else:
            data = parse_theme_file(raw)
            data["name"] = self.backend.suggest_theme_name(theme_library.validate_name(data.get("name", path.stem)))
        result = self.draft(data=data)
        token = uuid.uuid4().hex
        self.import_ticket = (token, self.epoch(), str(path), digest)
        return {**result, "importToken": token}

    def _import_source(self, token, creating):
        ticket = self.import_ticket
        if not creating or ticket is None or ticket[:2] != (token, self.epoch()):
            raise ValueError("Theme import preview expired")
        origin, digest = ticket[2:]
        if hashlib.sha256(Path(origin).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Theme file changed after preview: {origin}")
        return origin, digest

    def commit(self, params):
        backend = self.backend
        selected = str(params["theme"])
        creating = params.get("new", False)
        if type(creating) is not bool:
            raise ValueError("new must be a boolean")
        revision, baseline = params.get("settingsRevision"), params.get("baseline")
        if not creating and isinstance(baseline, dict) and self.preset_edit == (selected, revision, backend.theme_stem):
            selected = backend.theme_stem
        city = self.city_draft()
        alternate = selected != backend.theme_stem
        if alternate and not (params.get("artwork") is True and city is not None
                              and any(row["id"] == selected for row in backend.theme_choices())):
            raise RuntimeError(tr("ui.winui_engine.dispatch.43f245906a"))
        current = backend.theme_data(selected) if alternate else backend.current_style_data()
        data = params["data"]
        picker = FontPicker()
        if revision is not None and revision != self.revision(None if alternate else current):
            if creating or not isinstance(baseline, dict) or not isinstance(data, dict):
                raise RuntimeError(tr("ui.winui_engine.dispatch.69d8708938"))
            data = merge_theme_input(baseline, data, picker.apply(sanitize_theme_data(current)))
        data = picker.apply(validate_theme_draft(data, current))
        record = backend.user_themes.get(selected)
        name = params.get("name", data.get("name"))
        identity = selected if record and not creating else None
        base = params.get("baseTheme", backend.theme_preset_origin(selected) if record else selected)
        source = None
        if params.get("importToken") is not None:
            source = self._import_source(params["importToken"], creating)
            identity = backend.imported_theme(*source)
            base = None
        with self.samples.lock:
            if creating or alternate:
                backend.save_personal_theme(data, identity=identity, base_id=base, name=name, source=source)
            else:
                # 草稿只含可编辑外观。预设中的运行时 POI 参数不能触发个人主题派生。
                if record is None and name in (None, current.get("name")) and data == picker.apply(sanitize_theme_data(current)):
                    return {"applied": False, "saved": False, "theme": backend.theme_stem}
                backend.commit_current_theme(data, name)
        self.samples.thumbnail(backend.theme_stem)
        if source is not None:
            self.import_ticket = None
        if city is not None:
            city.pop("themeData", None)
            city.pop("themeId", None)
        return {"applied": True, "saved": True, "theme": backend.theme_stem}

    def delete(self, params):
        if params["settingsRevision"] != self.revision():
            raise ValueError("Theme changed after the deletion confirmation")
        identity = params["theme"]
        with self.samples.lock:
            self.backend.delete_personal_theme(identity)
            self.samples.forget(identity)
        return {"deleted": identity, "draft": self.draft()}

    def resolve_appearance(self, params):
        result = theme_pairing.resolve(self.backend, params)
        for option in result.get("options", ()):
            if not option["builtin"] and not (option["preview"] or "").endswith(".pdf"):
                self.samples.queue_thumbnail(option["id"])
        return result

    def select(self, params):
        changed = self.backend.set_theme(str(params["theme"]))
        if changed:
            self.preset_edit = None
        return {"changed": changed, "snapshot": self.snapshot()}
