"""深浅主题配对、两类提示偏好及增量编辑。"""
from copy import deepcopy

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


def appearance_pair(backend, identity):
    from .theme_catalog import BUILTIN_PAIRS, PRESET_LABELS

    pairs = BUILTIN_PAIRS if identity in PRESET_LABELS else preferences(backend._settings["values"])["pairs"]
    return pair_for(pairs, identity)


def preset_match(backend, pairs, source):
    from .theme_catalog import BUILTIN_PAIRS

    pair = pair_for(BUILTIN_PAIRS, source)
    if not pair:
        return None
    dark = source == pair[1]
    preset = pair[0 if dark else 1]
    occupied = set(pairs) | set(pairs.values())
    candidates = [key for key in backend.user_themes
                  if key not in occupied and backend.theme_preset_origin(key) == preset]
    return dark, preset, candidates


def unpaired_match(backend, pairs, identity):
    if backend._theme_migration_aborted or pair_for(pairs, identity):
        return None
    return preset_match(backend, pairs, backend.theme_preset_origin(identity))


def remember_pair(values, identity, partner, is_dark):
    settings = preferences(values)
    light, dark = (partner, identity) if is_dark else (identity, partner)
    values["theme_appearance"] = dict(settings, pairs=settings["pairs"] | {light: dark})
    return light, dark


def choice_needed(backend):
    pairs = preferences(backend._settings["values"])["pairs"]
    match = unpaired_match(backend, pairs, backend.theme_stem)
    return bool(match and len(match[2]) > 1)


def info(backend):
    settings = preferences(backend._settings["values"])
    current = backend.theme_stem
    pairs = settings["pairs"]
    pair = pair_for(pairs, current)
    match = None if pair else unpaired_match(backend, pairs, current)
    dark = current == pair[1] if pair else bool(match and match[0])
    candidates = [{"id": key, "name": backend.user_themes[key]["name"]} for key in match[2]] if match else []
    return {**{key: settings[key] for key in ("sync", "manual", "system")},
            "theme": current, "name": backend.theme_display(),
            "dark": dark,
            "partner": pair[0 if dark else 1] if pair else "", "candidates": candidates,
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
        match = unpaired_match(backend, settings["pairs"], current)
        if not match or partner not in match[2]:
            raise ValueError("Expected an unpaired theme from the corresponding preset")
        remember_pair(values, current, partner, match[0])
    backend._save_theme_library(values, backend.theme_stem)
    return {"saved": True}


def resolve(backend, params):
    identity, dark, reason = params["theme"], params["dark"], params["reason"]
    if reason not in ("manual", "system") or type(dark) is not bool:
        raise ValueError("Invalid map appearance request")
    settings = preferences(backend._settings["values"])
    from .theme_catalog import PRESET_LABELS, theme_choice
    if not isinstance(identity, str) or (identity not in PRESET_LABELS and identity not in backend.user_themes):
        raise ValueError("Unknown theme")
    result = {"theme": identity}
    pair = appearance_pair(backend, identity)
    if not pair and identity not in PRESET_LABELS:
        match = unpaired_match(backend, settings["pairs"], identity)
        if match and len(match[2]) == 1:
            values = backend._collect_settings_values()
            pair = remember_pair(values, identity, match[2][0], match[0])
            backend._save_theme_library(values, backend.theme_stem)
            result["pairingChanged"] = True
    action = settings[reason]
    if not pair or pair[int(dark)] == identity or action == "keep":
        return result
    target = pair[int(dark)]
    if action == "switch":
        return {**result, "theme": target}
    manual = reason == "manual"

    def label(key, **fields):
        return tr("gui.theme.pair." + key, **fields)

    def option(key, button):
        theme = theme_choice(backend, key)
        mode = label("dark" if key == pair[1] else "light")
        return {**theme, "mode": mode, "button": label(button, mode=mode),
                "preference": "keep" if manual and key == identity else "switch"}

    # 窗口提示的勾选框始终表示以后自动跟随，手选提示才记忆本次按钮。
    source = option(identity, "selected" if manual else "retain")
    matching = option(target, "matching" if manual else "use")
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
    pair = pair_for(settings["pairs"], identity)
    create_other = False
    if pair:
        sibling = pair[0 if identity == pair[1] else 1]
    else:
        source = base_id if creating else backend.theme_preset_origin(identity)
        match = preset_match(backend, settings["pairs"], source)
        if not match:
            return
        dark, preset, candidates = match
        if len(candidates) == 1:
            sibling = candidates[0]
            remember_pair(values, identity, sibling, dark)
        elif creating and not candidates:
            sibling = preset
            create_other = True
        else:
            return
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
        remember_pair(values, identity, other, dark)
    else:
        records[sibling] = dict(records[sibling], data=data, base=None)
