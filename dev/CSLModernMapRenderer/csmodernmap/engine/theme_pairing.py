"""深浅主题配对、两类提示偏好及增量编辑。"""
from copy import deepcopy
from typing import NamedTuple

from .. import pixel_sizes, theme_library
from ..fonts import FontPicker
from ..i18n import tr
from ..theme_contract import validate_theme_values

DEFAULTS = {"sync": True, "manual": "ask", "system": "ask", "pairs": {}}
ACTIONS = ("ask", "switch", "keep")
# “system” 沿用已存的偏好键。客户端传入的是当前窗口的实际外观。
LABELS = ("title", "sync", "hint", "partner", "save", "cancel")
SWITCH_LABELS = ("manual", "system", "reset", *(f"{reason}_{action}"
                 for reason in ("manual", "system") for action in ACTIONS))


def preferences(values):
    return values.get("theme_appearance", DEFAULTS)


def _validate_options(options):
    if "sync" in options and type(options["sync"]) is not bool:
        raise ValueError("Invalid theme sync setting")
    if any(key in options and options[key] not in ACTIONS for key in ("manual", "system")):
        raise ValueError("Invalid theme appearance action")


def validate(settings, records):
    if not isinstance(settings, dict) or not DEFAULTS.keys() <= settings.keys():
        raise ValueError("Incomplete theme appearance settings")
    _validate_options(settings)
    pairs = settings["pairs"]
    if not isinstance(pairs, dict):
        raise ValueError("Invalid personal theme pairs")
    seen = set()
    for light, dark in pairs.items():
        for identity in (light, dark):
            if not isinstance(identity, str) or identity not in records or identity in seen:
                raise ValueError("Unknown or already paired personal theme")
            seen.add(identity)


def pair_for(pairs, identity):
    if identity in pairs:
        return identity, pairs[identity]
    return next(((light, dark) for light, dark in pairs.items() if dark == identity), None)


class Pairing(NamedTuple):
    dark: bool = False
    linked: str | None = None
    candidates: tuple[str, ...] = ()
    preset: str | None = None

    @property
    def partner(self):
        return self.candidates[0] if len(self.candidates) == 1 else self.linked

    @property
    def needs_choice(self):
        return len(self.candidates) > 1


def preset_match(backend, pairs, source):
    from .theme_catalog import BUILTIN_PAIRS

    pair = pair_for(BUILTIN_PAIRS, source)
    if not pair:
        return Pairing(dark=source == "dark")
    dark = source == pair[1]
    preset = pair[0 if dark else 1]
    occupied = set(pairs) | set(pairs.values())
    candidates = tuple(key for key in backend.user_themes
                       if key not in occupied and backend.theme_preset_origin(key) == preset)
    return Pairing(dark, candidates=candidates, preset=preset)


def appearance_pair(backend, identity):
    """只查询配对关系。唯一候选在切换或编辑时才保存。"""
    from .theme_catalog import BUILTIN_PAIRS, DARK_BASES, PRESET_LABELS

    if backend._theme_migration_aborted:
        return Pairing()
    if identity in PRESET_LABELS:
        return Pairing(identity == "dark" or identity in DARK_BASES,
                       DARK_BASES.get(identity) or BUILTIN_PAIRS.get(identity))
    pairs = preferences(backend._settings["values"])["pairs"]
    pair = pair_for(pairs, identity)
    if pair:
        dark = identity == pair[1]
        return Pairing(dark, pair[0 if dark else 1])
    return preset_match(backend, pairs, backend.theme_preset_origin(identity))


def remember_pair(values, identity, partner, is_dark):
    settings = preferences(values)
    light, dark = (partner, identity) if is_dark else (identity, partner)
    values["theme_appearance"] = dict(settings, pairs=settings["pairs"] | {light: dark})


def info(backend):
    if backend._theme_migration_aborted:
        raise ValueError(backend.theme_load_error)
    settings = preferences(backend._settings["values"])
    current = backend.theme_stem
    match = appearance_pair(backend, current)
    candidates = [{"id": key, "name": backend.user_themes[key]["name"]} for key in match.candidates]
    return {**{key: settings[key] for key in ("sync", "manual", "system")},
            "theme": current, "name": backend.theme_display(),
            "dark": match.dark,
            "partner": match.partner or "", "candidates": candidates,
            "labels": {key: tr("gui.theme.pair." + key) for key in (*LABELS, *SWITCH_LABELS)}}


def configure(backend, params):
    if backend._theme_migration_aborted:
        raise ValueError(backend.theme_load_error)
    _validate_options(params)
    values = backend._collect_settings_values()
    settings = preferences(values) | {key: params[key] for key in ("sync", "manual", "system") if key in params}
    values["theme_appearance"] = settings
    if "partner" in params:
        current, partner = params.get("theme"), params["partner"]
        if current != backend.theme_stem or current not in backend.user_themes:
            raise ValueError("Expected the selected personal theme")
        match = appearance_pair(backend, current)
        if partner not in match.candidates:
            raise ValueError("Expected an unpaired theme from the corresponding preset")
        remember_pair(values, current, partner, match.dark)
    backend._save_theme_library(values, backend.theme_stem)
    return {"saved": True}


def resolve(backend, params):
    identity, dark, reason = params["theme"], params["dark"], params["reason"]
    if reason not in ("manual", "system") or type(dark) is not bool:
        raise ValueError("Invalid map appearance request")
    from .theme_catalog import PRESET_LABELS, theme_choice
    if not isinstance(identity, str) or (identity not in PRESET_LABELS and identity not in backend.user_themes):
        raise ValueError("Unknown theme")
    result = {"theme": identity}
    match = appearance_pair(backend, identity)
    target = match.partner
    if not target:
        return result
    if not match.linked:
        values = backend._collect_settings_values()
        remember_pair(values, identity, target, match.dark)
        backend._save_theme_library(values, backend.theme_stem)
        result["pairingChanged"] = True
    action = preferences(backend._settings["values"])[reason]
    if match.dark == dark or action == "keep":
        return result
    if action == "switch":
        return {**result, "theme": target}
    manual = reason == "manual"

    def label(key, **fields):
        return tr("gui.theme.pair." + key, **fields)

    def option(key, is_dark, button):
        theme = theme_choice(backend, key)
        mode = label("dark" if is_dark else "light")
        return {**theme, "mode": mode, "button": label(button, mode=mode),
                "preference": "keep" if manual and key == identity else "switch"}

    # 窗口提示的勾选框始终表示以后自动跟随，手选提示才记忆本次按钮。
    source = option(identity, match.dark, "selected" if manual else "retain")
    matching = option(target, dark, "matching" if manual else "use")
    return {**result, "alternative": target,
            "options": [source, matching] if manual else [matching, source],
            "title": label("manual_title", name=source["galleryName"]) if manual else label("system_title"),
            "message": (label("manual_message", mode=source["mode"], window=matching["mode"]) if manual else
                        label("system_message", window=matching["mode"], name=source["galleryName"], mode=source["mode"])),
            "remember": label("remember" if manual else "follow"), "unavailable": label("unavailable")}


def unlink(values, identity):
    settings = preferences(values)
    old = pair_for(settings["pairs"], identity)
    if old:
        settings = values["theme_appearance"] = deepcopy(settings)
        del settings["pairs"][old[0]]


def _changes(before, after):
    # 不联动阴影偏移、虚线序列和水印边距等数组，也不传播编辑器自动替代的缺失字体。
    old = dict(pixel_sizes.walk(before))
    fonts = None
    for path, value in pixel_sizes.walk(after):
        if old.get(path) == value or any(part.isdigit() for part in path.split(".")):
            continue
        if path.endswith(".font"):
            if fonts is None:
                fonts = FontPicker()
            if value == fonts.select(old.get(path, "")):
                continue
        elif not path.endswith((".bold", ".italic", ".footprint_scale")) and not pixel_sizes.field_rule(path):
            continue
        yield path, value


def partner(settings, identity):
    if settings["sync"]:
        pair = pair_for(settings["pairs"], identity)
        if pair:
            return pair[1] if pair[0] == identity else pair[0]


def paired_history(backend, previous):
    """保留另一版独有的旧尺寸。撤销时不能直接套用当前版的旧值。"""
    other = partner(preferences(backend._settings["values"]), backend.theme_stem)
    if not other or previous.get(other) is backend.user_themes[other]:
        return ()
    after = backend.user_themes[other]["data"]
    if other in previous:
        before = previous[other]["data"]
    else:
        before = backend.theme_data(backend.theme_preset_origin(other))
        before["name"] = after["name"]
    return other, before, after


def replay_edit(values, identity, replay):
    # 关闭同步、解除配对或另行编辑后，不用旧历史覆盖另一版。
    if not replay:
        return
    other, expected, target = replay
    records = values["user_themes"]
    if partner(preferences(values), identity) == other and records[other]["data"] == expected:
        records[other] = dict(records[other], data=deepcopy(target))


def sync_edit(backend, values, identity, base_id, creating):
    settings = preferences(values)
    if not settings["sync"]:
        return
    records = values["user_themes"]
    from .theme_catalog import PRESET_LABELS
    original = base_id if creating else identity
    match = (preset_match(backend, settings["pairs"], base_id) if creating
             else appearance_pair(backend, identity))
    sibling = match.partner
    create_other = creating and not sibling and not match.needs_choice
    if create_other:
        sibling = match.preset
    if not sibling:
        return
    if not create_other and not match.linked:
        remember_pair(values, identity, sibling, match.dark)
    before = backend.theme_data(original)
    edited = records[identity]["data"]
    changes = dict(_changes(before, edited))
    if not create_other and not changes:
        return
    data = backend.theme_data(sibling)
    # 同步同名分组的字段。个人主题可能没有某类道路，不能只凭一项宽度创建不完整的道路样式。
    for path, value in changes.items():
        *parents, field = path.split(".")
        target = data
        for key in parents:
            if key not in target:
                break
            target = target[key]
        else:
            target[field] = value
    validate_theme_values(data)
    if create_other:
        name = theme_library.unique_name(tr(PRESET_LABELS[sibling]) + " · " + tr("gui.theme.personal"),
                                         [record["name"] for record in records.values()])
        other = theme_library.new_id()
        records[other] = backend._personal_record(name, data, sibling)
        remember_pair(values, identity, other, match.dark)
    else:
        records[sibling] = dict(records[sibling], data=data, base=None)
