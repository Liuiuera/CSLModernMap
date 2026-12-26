"""用引擎生成地铁草稿，经编辑器的宿主消息接口保存、重开和出图。"""
import base64
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "dev/third_party/rmp/dist-embed"


def local_bundle(route):
    url = urlsplit(route.request.url)
    file = (BUNDLE / url.path.lstrip("/")).resolve()
    if url.hostname == "rmp.invalid" and file.is_relative_to(BUNDLE) and file.is_file():
        route.fulfill(path=file)
    else:
        route.abort()


def run(engine):
    engine.call("setTransitLines", metro=True, lineIds=[4001, 4002])
    assert engine.call("prepareRmpProject", requestId="rail")["started"]
    draft = engine.wait("rmpProjectReady", requestId="rail", documentEpoch=engine.epoch)["draft"]
    data = draft["project"]["cmmDraft"]
    stations = data["stations"]
    assert data["river_style"] and data["water"]
    assert len({(s["x"], s["y"]) for s in stations}) == len(stations)
    assert len(stations) == 6 and [s["name"] for s in stations if s["transfer"]] == ["中央站"]
    chains = {line["source_line_id"]: line["chains"][0] for line in data["lines"]}
    assert set(chains) == {4001, 4002} and len(set(chains[4001])) == len(chains[4001]) == 3
    assert len(chains[4002]) == 5 and len(set(chains[4002])) == 4 and chains[4002][0] == chains[4002][-1]
    engine.record("rmp", "draft", stations=len(stations), lines=list(chains))

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page()
        page.route("**/*", local_bundle)
        page.add_init_script("""window.replies = []
            window.chrome ??= {}
            window.chrome.webview = {postMessage(m) {
                if (m.type === 'ready') document.documentElement.dataset.ready = 'true'
                replies.push(m)
            }, addEventListener() {}}""")
        page.goto("https://rmp.invalid/embed.html")
        page.locator('html[data-ready="true"]').wait_for(state="attached", timeout=15000)

        def send(command, expected, *, project_id=draft["projectId"], **params):
            msg = dict(type=command, protocolVersion=1, requestId=command, projectId=project_id, **params)
            reply = page.evaluate("""async m => {
                replies.length = 0
                await window.cslRmp.dispatch(m)
                return replies.find(r => r.requestId === m.requestId)
            }""", msg)
            assert reply and reply["type"] == expected and reply["projectId"] == msg["projectId"], command
            return reply

        state = send("loadProject", "loaded", project=draft["project"], fit=True)["state"]
        for key in ("showNames", "showDefaultNames", "gridLines", "snapLines", "detailsVisible", "showWaterControls"):
            for value in (not state[key], state[key]):
                updated = send("setViewOptions", "editorState", options={key: value})
                assert updated["state"][key] == value, key
            engine.record("rmp", key)

        def save():
            return send("saveProject", "project")["project"]

        before = save()["graph"]
        nodes = {n["key"]: n["attributes"] for n in before["nodes"]}
        for station in stations:
            attrs = nodes["stn_cmm_" + station["id"]]
            assert attrs[attrs["type"]]["preciseNameOffsets"] == station["name_offset"]
        edges = [e for e in before["edges"] if "cmmSourceLineId" in e["attributes"]]
        assert len(edges) == 6
        for edge in edges:
            a, b = (edge[key].removeprefix("stn_cmm_") for key in ("source", "target"))
            orientations = data["edge_orientations"]
            flip = orientations[f"{a}|{b}"] if f"{a}|{b}" in orientations else not orientations[f"{b}|{a}"]
            assert edge["attributes"]["diagonal"]["startFrom"] == ("to" if flip else "from")
        engine.record("rmp", "river-layout", edges=len(edges))
        tools = send("getTools", "tools")["tools"]
        modes = [item["id"] for item in tools["stations"] + tools["elements"]]
        modes += [f"line-{path}/{style['id']}" for style in tools["styles"] for path in style["paths"]]
        assert tools["stations"] and tools["elements"] and tools["styles"] and tools["facilities"]
        for mode in ["select", *modes, "free"]:
            assert send("setMode", "editorState", mode=mode)["state"]["mode"] == mode, mode
        insertions = [{"kind": "title", "title": "双湾市"}, {"kind": "legend"}]
        insertions += [dict(kind="facility", facility=item["id"]) for item in tools["facilities"]]
        for item in insertions:
            assert send("beginInsert", "editorState", insertion=item)["state"]["insertion"] == item
            assert send("cancelInsert", "editorState")["state"]["insertion"] is None
        assert save()["graph"] == before
        engine.record("rmp", "tools", modes=len(modes)+2, insertions=len(insertions))
        send("rotateMap", "rotated", delta=90)
        rotated = save()
        assert rotated["graph"]["attributes"]["cmmRotation"]["angle"] == 90
        assert rotated["graph"]["nodes"] == before["nodes"] and rotated["graph"]["edges"] == before["edges"]
        send("undo", "historyChanged")
        assert save()["graph"] == before
        send("redo", "historyChanged")
        assert save()["graph"] == rotated["graph"]
        file = engine.folder / "双湾市.rmp.json"
        file.write_text(json.dumps(rotated, ensure_ascii=False), encoding="utf-8")
        send("loadProject", "loaded", project=json.loads(file.read_text(encoding="utf-8")))
        assert save()["graph"] == rotated["graph"]
        engine.record("rmp", "history-and-reopen")
        svg = send("export", "exported", format="svg")["data"]
        assert ElementTree.fromstring(svg).tag.endswith("}svg") and "中央站" in svg
        png = send("export", "exported", format="png", transparent=True, scale=100)["data"]
        with Image.open(BytesIO(base64.b64decode(png))) as image:
            assert image.format == "PNG" and image.getchannel("A").getextrema() == (0, 255)
            engine.record("rmp", "svg-and-png", size=image.size)

        legacy = json.loads((ROOT / "tests/renderer/fixtures/rmp-legacy-project.json").read_bytes())
        send("loadProject", "loaded", project=legacy)
        send("loadProject", "error", project_id="invalid", project={**legacy, "version": 78})
        assert save()["graph"] == legacy["graph"]
        engine.record("rmp", "legacy-and-rejected-import", version=legacy["version"])
