"""把旧版引擎保存的最小用户档案交给现版，核对首次打开、导出和重启。"""
from contextlib import closing
from copy import deepcopy
import gzip
from hashlib import sha256
import json
from pathlib import Path
import traceback

from PIL import Image
import yaml

from driver import Engine
import old_maps

PROFILES = Path(__file__).with_name("public_profiles.json.gz")
JOURNAL = "theme-migration-3.1.pending.json"


def read(path):
    return json.loads(path.read_bytes())


def seed(folder, profile):
    user = folder / "UserData"
    user.mkdir(parents=True)
    for key in ("settings", "views"):
        if key in profile:
            (user / (key + ".json")).write_text(json.dumps(profile[key], ensure_ascii=False), encoding="utf-8")
    if "yaml" in profile:
        (user / "styles").mkdir()
        (user / "styles/apple_maps.yaml").write_bytes(profile["yaml"].encode())
    return user


def backups(user):
    return {p.relative_to(user).as_posix(): p.read_bytes()
            for p in (user / "theme-backups").rglob("*") if p.is_file()}


def check_legacy(user, original, profile, theme, state):
    backup, = (user / "theme-backups").glob("settings-3.1-*")
    for name, raw in original.items():
        assert (backup / name).read_bytes() == raw, name
    sources = read(backup / "sources.json")
    assert len(sources) == int("yaml" in profile)
    if sources:
        path = user / "styles/apple_maps.yaml"
        raw = profile["yaml"].encode()
        item, = sources
        assert Path(item["source"]).samefile(path) and item["sha256"] == sha256(raw).hexdigest()
        assert (backup / item["backup"]).read_bytes() == path.read_bytes() == raw

    views = read(user / "views.json")
    assert views["version"] == 3 and "theme_sizes" not in views["migration"]
    assert "size" not in views["transit"]["stations"]
    assert theme["transports"]["station"]["diameter"] == 10
    assert theme["size_contract"] == "pixel-v2"
    # 旧版视图 1 实际保存的 palette_index 是 0。视图 2 直接存储 soft。
    expected = "game" if profile["views"]["version"] == 1 else "soft"
    assert state["transitOptions"]["line_color_mode"] == expected
    assert state["transitOptions"]["base_road"] is False
    values = read(user / "settings.json")["values"]
    assert "guir_style_overrides" not in values
    personal = values["user_themes"][state["theme"]]
    assert personal["legacyBase"] == "modern" and personal["sourceSetting"] == "apple_maps"


def public_profile(parent, key, profile, *, apply=False):
    folder = parent.folder / key
    if key == "6.7.5-apply":
        profile = deepcopy(profile)
        profile["settings"]["values"].update(layer_district=True, layer_zone=True)
    user = seed(folder, profile)
    original = {p.name: p.read_bytes() for p in user.glob("*.json")}
    legacy = profile["settings"]["version"] == 3
    chained = "previous" in profile["source"]
    source = profile["settings"]["values"]
    with closing(Engine(folder, parent.results)) as engine:
        engine.start()
        state = engine.snapshot()
        identity = state["theme"]
        ids = {p["id"] for p in state["themes"] if not p["builtin"]}
        assert not state["themeLoadError"] and identity in ids and len(ids) == 1 + ("yaml" in profile)
        assert not state["layers"]["building"] and state["layers"]["water"]
        if key == "6.7.5-apply":
            assert not state["layers"]["district"] and state["layers"]["zone"]
        theme = engine.call("getThemeDraft")["data"]
        assert theme["water"]["color"] == "#125FAD"
        if legacy:
            check_legacy(user, original, profile, theme, state)
        else:
            assert identity == source["style_var"] and not backups(user)
            if chained:
                assert state["transitOptions"]["line_color_mode"] == "soft"
                assert theme["transports"]["station"]["diameter"] == 10
                assert theme["railway"]["train"]["width"] == 3.2
            else:
                assert theme["railway"]["train"]["width"] == 6.25

        notice = state["themeUpdate"]
        latest = key.startswith("6.7.5-")
        origin = "6.7.3" if legacy else "6.7.5" if latest else "6.7.4"
        assert notice["theme"] == identity and notice["toVersion"] == "6.8"
        assert notice["fromVersion"] == origin
        changes = {tuple(row["path"]): row for row in notice["changes"]}
        if latest:
            # 6.7.5 已采用新版铁路样式，不能再次提议覆盖玩家的线宽。
            assert not any(path[0] == "railway" for path in changes)
        elif not legacy and not chained:
            width = changes["railway", "train", "width"]
            assert width["conflict"] and (width["before"], width["after"]) == (6.25, 2.7)
        if not legacy:
            circle = changes["poi_icons", "bg_circle_size"]
            assert circle["after"] == 26 and circle["conflict"] == chained
        if apply:
            traffic = engine.call("getThemeDraft", theme="modern")["data"]["traffic"]
            traffic_changes = {path[1]: row for path, row in changes.items() if path[0] == "traffic"}
            assert set(traffic_changes) == {"free", "slow", "busy", "heavy", "standstill"}
            assert all(row["after"] == traffic[field] for field, row in traffic_changes.items())
            assert not any(row["conflict"] for row in traffic_changes.values())
        engine.call("acknowledgeThemeUpdate", apply=apply, theme=identity,
                    revision=notice["revision"], sourceDigest=notice["sourceDigest"])
        assert engine.snapshot()["themeUpdate"] is None

        expected = deepcopy(theme)
        if apply:
            expected["poi_icons"]["bg_circle_size"] = 26
            expected["traffic"] = traffic
            if not latest:
                expected["railway"] = engine.call("getThemeDraft", theme="modern")["data"]["railway"]
                assert expected["railway"]["train"]["width"] == 2.7
        assert engine.call("getThemeDraft")["data"] == expected
        with Image.open(engine.png("迁移后", 1024)) as image:
            assert image.size == (1024, 1024) and image.convert("RGB").getpixel((572, 469)) == (18, 95, 173)

    settings = read(user / "settings.json")
    assert settings["version"] == 3.1 and not (user / JOURNAL).exists()
    saved = settings["values"]["user_themes"][identity]
    if notice:
        assert saved["presetUpdateDecision"] == ("applied" if apply else "kept")
    copies = list((user / "theme-backups").glob("preset-*.yaml"))
    assert len(copies) == int(apply)
    if not legacy:
        # 桌面字体选择器可以映射不可用字体，磁盘中的玩家原字体必须保留。
        old = source["user_themes"][identity]["data"]
        if apply:
            assert yaml.safe_load(copies[0].read_bytes()) == old
            updated = deepcopy(old)
            for field in ("land_use", "procedural_objects"):
                updated.pop(field, None)
            for field in ("district", "zone"):
                updated.get(field, {}).pop("enabled", None)
            updated["poi_icons"]["bg_circle_size"] = 26
            updated["traffic"] = traffic
            if not latest:
                updated["railway"] = expected["railway"]
            assert saved["data"] == updated
        else:
            assert saved["data"] == old

    preserved = backups(user)
    with closing(Engine(folder, parent.results)) as reopened:
        reopened.start(recent=[str(parent.city)])
        again = reopened.snapshot()
        assert again["theme"] == identity and not again["themeLoadError"] and again["themeUpdate"] is None
        assert {p["id"] for p in again["themes"] if not p["builtin"]} == ids
        assert reopened.call("getThemeDraft")["data"] == expected
        assert not again["layers"]["building"] and again["transitOptions"] == state["transitOptions"]
        assert all(again["layers"][layer] == state["layers"][layer] for layer in ("district", "zone"))
    assert backups(user) == preserved and not (user / JOURNAL).exists()
    assert read(user / "settings.json")["values"]["user_themes"] == settings["values"]["user_themes"]
    parent.record("upgrade", key, source=profile["source"], themes=len(ids), restarted=True,
                  views=profile.get("views", {}).get("version"), backups=len(preserved),
                  decision=saved.get("presetUpdateDecision"), changes=len(notice["changes"]) if notice else 0,
                  trainWidth=expected["railway"]["train"]["width"], river="#125FAD")


def interrupted(parent, profile):
    # 用一次正常升级产生的备份和目标摘要，重建只有 views.json 已提交的状态。
    folder = parent.folder / "interrupted"
    user = seed(folder, profile)
    settings = user / "settings.json"
    with closing(Engine(folder, parent.results)) as first:
        first.start()
        expected = first.call("getThemeDraft")["data"]
        target = sha256(settings.read_bytes()).hexdigest()
    backup, = (user / "theme-backups").glob("settings-3.1-*")
    originals = {name: sha256((backup / name).read_bytes()).hexdigest() for name in ("settings.json", "views.json")}
    settings.write_bytes((backup / "settings.json").read_bytes())
    assert read(settings)["version"] == 3 and read(user / "views.json")["version"] == 3
    journal = user / JOURNAL
    journal.write_text(json.dumps(dict(backup=backup.name, originals=originals, targetDigest=target)), encoding="utf-8")
    preserved = backups(user)
    with closing(Engine(folder, parent.results)) as retry:
        retry.start()
        assert not retry.snapshot()["themeLoadError"]
        assert retry.call("getThemeDraft")["data"] == expected
    assert not journal.exists() and backups(user) == preserved
    assert read(settings)["version"] == 3.1 and read(user / "views.json")["version"] == 3
    parent.record("upgrade", "interrupted", restored=True)


def settings_version(parent, version):
    folder = parent.folder / f"settings-{version}"
    values = {"language": "en", "style_var": "Google", "accurate_intersections": False, "layer_building": False}
    user = seed(folder, {"settings": {"version": version, "values": values}})
    path = user / "settings.json"
    raw = path.read_bytes()
    with closing(Engine(folder, parent.results)) as engine:
        engine.start()
        state = engine.snapshot()
        if version == 4:
            assert "Unsupported settings version" in state["themeLoadError"]
        else:
            assert state["theme"] == "warm_natural" and not state["layers"]["building"]
    if version == 4:
        assert path.read_bytes() == raw and not backups(user)
    else:
        saved = read(path)
        assert saved["version"] == 3.1 and saved["values"]["accurate_intersections"] is True
        assert saved["values"].get("language") == ("en" if version == 2 else None)
    parent.record("settingsVersion", str(version), unchanged=raw == path.read_bytes())


def bad_origin(parent, profile):
    folder = parent.folder / "invalid-origin"
    profile = deepcopy(profile)
    values = profile["settings"]["values"]
    values["user_themes"][values["style_var"]]["legacyBase"] = ["modern"]
    user = seed(folder, profile)
    with closing(Engine(folder, parent.results)) as engine:
        engine.start()
        state = engine.snapshot()
        assert state["theme"] == values["style_var"] and state["themeUpdate"] is None
        assert {"modern", "modern_dark"} <= {p["id"] for p in state["themes"] if p["builtin"]}
        assert not state["layers"]["building"]
        assert state["fields"]["water.color"] == "#125FAD"
    assert read(user / "settings.json")["values"]["user_themes"] == values["user_themes"]
    parent.record("upgrade", "invalid-origin", gallery=True, preserved=True)


def run(engine):
    profiles = json.loads(gzip.decompress(PROFILES.read_bytes()))
    for version in ("6.7.2f4", "6.7.3", "6.7.3-via-6.7.4f1", "6.7.4f1", "6.7.5"):
        choices = ("keep", "apply") if version in ("6.7.4f1", "6.7.5") else ("",)
        for choice in choices:
            key = f"{version}-{choice}" if choice else version
            try:
                public_profile(engine, key, profiles[version], apply=choice == "apply")
            except (AssertionError, RuntimeError, OSError, KeyError, ValueError):
                engine.fail("upgrade", key, traceback.format_exc(limit=-2))
    interrupted(engine, profiles["6.7.2f4"])
    for version in (1, 2, 4):
        settings_version(engine, version)
    bad_origin(engine, profiles["6.7.4f1"])
    old_maps.run(engine)
