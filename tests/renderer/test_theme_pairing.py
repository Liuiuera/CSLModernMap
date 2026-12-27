"""Map appearance policy, paired personal themes and editing through the desktop protocol."""
import io
from copy import deepcopy

import pytest
from csmodernmap.engine.theme_catalog import BUILTIN_PAIRS
from csmodernmap.winui_engine import EngineServer
from test_theme_library_v31 import backend_at, write_settings


def protocol(backend):
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    return lambda method, **params: server.dispatch(method, {"documentEpoch": 0, **params})


@pytest.mark.parametrize("reason", ["manual", "system"])
def test_groups_and_switching(tmp_path, reason):
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        choices = {row["id"]: row for row in call("getThemeDraft")["themes"]}
        assert len(choices) == 12
        assert choices["dark"]["group"] == "dark"
        assert choices["satellite"]["group"] == "light"
        for light, dark in BUILTIN_PAIRS.items():
            assert choices[light]["group"] == "light" and choices[dark]["group"] == "dark"
            assert choices[light]["name"] == choices[dark]["galleryName"]
            for source, target, mode in ((light, dark, True), (dark, light, False)):
                result = call("resolveThemeAppearance", theme=source, dark=mode, reason=reason)
                expected = [source, target] if reason == "manual" else [target, source]
                assert [row["id"] for row in result["options"]] == expected
                assert result["title"] and result["message"] and result["remember"]
                for row in result["options"]:
                    assert row["preference"] == ("keep" if reason == "manual" and row["id"] == source else "switch")
                    assert row["preview"] == row["id"] and row["galleryName"] == choices[light]["name"]
                    assert row["mode"] in row["button"]
                    assert row["mode"] in result["message"]
                assert call("resolveThemeAppearance", theme=target, dark=mode, reason=reason) == {"theme": target}
        for source in ("dark", "satellite"):
            assert call("resolveThemeAppearance", theme=source, dark=source == "satellite", reason=reason) == {"theme": source}


def test_invalid_pair_on_disk_does_not_overwrite_preferences(tmp_path):
    path = write_settings(tmp_path, {"theme_appearance": {
        "sync": True, "manual": "keep", "system": "ask", "pairs": {"user_a": "user_b"}
    }}, version=3.1)
    before = path.read_bytes()
    with backend_at(tmp_path) as backend:
        assert backend._theme_migration_aborted
        assert "Unknown or already paired" in " ".join(backend.theme_migration_issues)
    assert path.read_bytes() == before


def test_prompt_only_reads_the_two_paired_previews(tmp_path, monkeypatch):
    from csmodernmap import theme_thumbnail

    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        a, b, _ = [backend.save_personal_theme(backend.theme_data(key), identity=None, base_id=key, name=key + " copy")
                   for key in ("modern", "modern_dark", "vintage")]
        backend.set_theme(a)
        call("setThemeAppearance", theme=a, partner=b, dark=False)
        requested = []
        monkeypatch.setattr(theme_thumbnail, "preview_url", lambda directory, key, data: requested.append(key))
        call("resolveThemeAppearance", reason="manual", dark=True, theme="bright")
        assert not requested
        call("resolveThemeAppearance", reason="system", dark=True, theme=a)
        assert requested == [a, b]


def test_remember_reset_independently_and_reject_stale_events(tmp_path):
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        call("setThemeAppearance", manual="keep")
        call("setThemeAppearance", system="switch")
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        for reason, expected in (("manual", "modern"), ("system", "modern_dark")):
            assert call("resolveThemeAppearance", reason=reason, dark=True, theme="modern") == {"theme": expected}
        with pytest.raises(RuntimeError):
            call("setThemeAppearance", documentEpoch=6, manual="ask")
        for invalid in ({"manual": True}, {"system": "invalid"}, {"sync": 1}):
            with pytest.raises(ValueError):
                call("setThemeAppearance", **invalid)
        assert call("getThemeAppearance")["manual"] == "keep"
        call("setThemeAppearance", manual="ask", system="ask")
        for reason in ("manual", "system"):
            assert "options" in call("resolveThemeAppearance", theme="bright_dark", dark=False, reason=reason)


@pytest.mark.parametrize("start", ["modern", "modern_dark"])
def test_paired_commit_creates_two_copies_and_propagates_only_new_edits(tmp_path, start):
    with backend_at(tmp_path) as backend:
        backend.set_theme(start)
        call = protocol(backend)
        assert not call("getThemeAppearance")["sync"]
        call("setThemeAppearance", sync=True)
        draft = call("getThemeDraft")
        edit = deepcopy(draft["data"])
        edit["roads"]["main"]["line_width"] = 12.75
        edit["roads"]["main"]["fill"] = "#ED7654"
        edit["roads"]["opacity"] = 0.53
        edit["poi_icons"]["icon_size"] = 21
        edit["buildings"]["border_width"] = 1.6
        result = call("commitThemeDraft", theme=start, settingsRevision=draft["settingsRevision"],
                      data=edit, baseline=draft["data"])
        a = result["theme"]
        b = call("getThemeAppearance")["partner"]
        assert set(backend.user_themes) == {a, b}
        prompt = call("resolveThemeAppearance", theme=a, dark=start == "modern", reason="manual")
        assert [row["id"] for row in prompt["options"]] == [a, b]
        assert all(row["preview"] is None for row in prompt["options"])
        assert [row["galleryName"] for row in prompt["options"]] == [backend.user_themes[k]["name"] for k in (a, b)]
        assert backend.theme_preset_origin(b) == ("modern" if start.endswith("_dark") else "modern_dark")
        other = backend.theme_data(b)
        assert other["roads"]["main"]["line_width"] == 12.75
        assert other["poi_icons"]["icon_size"] == 21
        assert other["buildings"]["border_width"] == 1.6
        assert other["roads"]["main"]["fill"] != "#ED7654" and other["roads"]["opacity"] != 0.53
        assert backend.theme_data(start)["roads"]["main"]["line_width"] != 12.75
        assert backend.set_theme(b)
        edit = backend.current_style_data()
        edit["labels"]["road"]["size"] = 17.5
        edit["labels"]["road"]["font"] = "Test font"
        backend.commit_current_theme(edit)
        assert backend.theme_data(a)["labels"]["road"]["size"] == 17.5
        assert backend.theme_data(a)["labels"]["road"]["font"] == "Test font"
        call("setThemeAppearance", sync=False)
        edit = backend.current_style_data()
        edit["poi_icons"]["icon_size"] = 19
        backend.commit_current_theme(edit)
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        opts = call("getThemeAppearance")
        assert opts["theme"] == b and opts["partner"] == a and not opts["sync"]
        call("setThemeAppearance", sync=True)
        edit = backend.current_style_data()
        edit["buildings"]["border_width"] = 1.4
        backend.commit_current_theme(edit)
        assert backend.theme_data(a)["poi_icons"]["icon_size"] == 21
        assert backend.theme_data(a)["buildings"]["border_width"] == 1.4
        assert call("resolveThemeAppearance", theme=b, dark=not opts["dark"], reason="manual")["options"][1]["id"] == a
        backend.delete_personal_theme(b)
        assert backend.set_theme(a)
        assert not call("getThemeAppearance")["partner"]


def test_sync_does_not_create_partial_roads_in_a_different_theme(tmp_path):
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        a = backend.save_personal_theme(backend.theme_data("bright"), identity=None, base_id="bright", name="Day")
        b = backend.save_personal_theme(backend.theme_data("modern_dark"), identity=None, base_id="modern_dark", name="Night")
        call("setThemeAppearance", theme=b, dark=True, partner=a, sync=True)
        backend.set_theme(a)
        edit = backend.current_style_data()
        edit["roads"]["main_tunnel"]["line_width"] = 29
        edit["roads"]["main"]["line_width"] = 24
        backend.commit_current_theme(edit)
        assert "main_tunnel" not in backend.theme_data(b)["roads"]
        assert backend.theme_data(b)["roads"]["main"]["line_width"] == 24
        assert backend.set_theme(b)


def test_manual_pair_preserves_both_themes_and_failure_is_atomic(tmp_path, monkeypatch):
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        ids = [backend.save_personal_theme(backend.theme_data(key), identity=None, base_id=key, name=key+" copy")
               for key in ("modern", "bright_dark", "bright")]
        first, second, third = ids
        before = deepcopy(backend.user_themes)
        call("setThemeAppearance", theme=third, partner=second, dark=False, sync=True)
        assert before == backend.user_themes
        backend.set_theme(first)
        assert call("getThemeAppearance")["candidates"] == []
        for invalid in (first, third, "modern", "missing"):
            with pytest.raises(ValueError):
                call("setThemeAppearance", theme=first, partner=invalid, dark=True)
        backend.set_theme(second)
        assert call("getThemeAppearance")["partner"] == third
        call("setThemeAppearance", theme=second, partner="", dark=True)
        call("setThemeAppearance", theme=second, partner=first, dark=True)
        assert call("getThemeAppearance")["partner"] == first
        edit = backend.current_style_data()
        edit["roads"]["main"]["line_width"] = 23
        monkeypatch.setattr(backend, "_write_settings", lambda *_: False)
        with pytest.raises(OSError):
            backend.commit_current_theme(edit)
        assert before == backend.user_themes


def test_undo_restores_individual_sizes_and_ignores_unpaired_history(tmp_path):
    with backend_at(tmp_path) as backend:
        call = protocol(backend)
        backend.set_theme("bright")
        call("setThemeAppearance", sync=True)
        call("setField", key="label.size.road", value=13)
        first = backend.theme_stem
        second = call("getThemeAppearance")["partner"]
        call("setThemeAppearance", sync=False)
        backend.set_theme(second)
        call("setField", key="label.size.road", value=19)
        backend.set_theme(first)
        call("setThemeAppearance", sync=True)
        call("setField", key="label.size.road", value=21)
        def sizes():
            return [backend.theme_data(key)["labels"]["road"]["size"] for key in (first, second)]
        assert sizes() == [21, 21]
        call("undoEdit", settingsRevision=call("getThemeDraft")["settingsRevision"])
        assert sizes() == [13, 19]
        call("redoEdit", settingsRevision=call("getThemeDraft")["settingsRevision"])
        assert sizes() == [21, 21]
        call("setThemeAppearance", theme=first, partner="", dark=False)
        call("undoEdit", settingsRevision=call("getThemeDraft")["settingsRevision"])
        assert sizes() == [13, 21]
