"""从空会话经桌面引擎协议加载双湾市。各专项不共享设置或文档。"""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "dev/CSLModernMapRenderer/main.py"
CITY = ROOT / "outputs/dualbay/双湾市.cmm"
REPORTS = ROOT / "outputs/dualbay-work"
CI_TASKS = ("daily", "ribbon", "themes", "options", "city", "viewer", "rmp", "files", "upgrade")
TASKS = (*CI_TASKS, "windows")


class Engine:
    def __init__(self, folder, results):
        self.folder, self.results = folder, results
        self.city = CITY
        self.epoch = self.seq = 0
        self.inbox = queue.Queue()
        self.events = []
        env = {k: v for k, v in os.environ.items() if not k.startswith("CSLMM_")}
        env.update(CSLMM_USER_DATA_DIR=str(folder / "UserData"), CSLMM_LANG="zh",
                   XDG_CONFIG_HOME=str(folder / "config"))
        if sys.platform == "darwin":
            env.update(CSLMM_NATIVE_DATA_DIR=str(folder / "UserData"), HOME=str(folder))
        with (folder / "engine.log").open("w", encoding="utf-8") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-B", "-X", "utf8", MAIN, "engine"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", stderr=log,
                env=env)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.inbox.put(line)
        self.inbox.put(None)

    def _receive(self, deadline):
        try:
            line = self.inbox.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("等待引擎响应超时") from None
        if line is None:
            raise RuntimeError("引擎已退出")
        msg = json.loads(line)
        event = msg.get("event")
        if event in {"error", "protocolError", "sceneError", "sceneDetailError", "rmpProjectError", "artworkError"}:
            raise RuntimeError(f"{event} {msg['payload'].get('message', msg['payload'])}")
        if event and event not in {"progress", "busy"}:
            self.events.append((event, msg["payload"]))
        return msg

    def call(self, method, **params):
        self.seq += 1
        params.setdefault("documentEpoch", self.epoch)
        line = json.dumps(dict(id=self.seq, method=method, params=params), allow_nan=False)
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + 30
        while True:
            msg = self._receive(deadline)
            if "event" in msg:
                continue
            assert msg["id"] == self.seq, (method, msg["id"])
            if "error" in msg:
                detail = msg["error"]
                raise RuntimeError(f"{method} {detail['code']} {detail['exceptionMessage']}")
            return msg["result"]

    def wait(self, name, timeout=20, **matches):
        deadline = time.monotonic() + timeout
        while True:
            for index, (event, payload) in enumerate(self.events):
                if event == name and all(payload.get(k) == v for k, v in matches.items()):
                    self.events.pop(index)
                    return payload
                if event == "documentOpenFailed":
                    raise RuntimeError(f"{event} {payload.get('message', payload)}")
            self._receive(deadline)

    def snapshot(self):
        return self.call("getSnapshot")

    def png(self, tag, size, *, warnings=(), **options):
        target = self.folder / (tag + ".png")
        result = self.call("export", context="normal", format="PNG", requestId=tag,
                           output={"size": size}, target=str(target), **options)
        assert result["started"], result
        done = self.wait("exportDone", requestId=tag, documentEpoch=self.epoch)
        assert done["warnings"] == list(warnings) and Path(done["path"]).samefile(target), done
        return target

    def record(self, group, key, **details):
        self.results.append(dict(group=group, key=key, status="pass", **details))

    def skip(self, group, key, reason):
        self.results.append(dict(group=group, key=key, status="skip", reason=reason))

    def fail(self, group, key, reason):
        self.results.append(dict(group=group, key=key, status="fail", reason=reason))

    def open(self, path, *, broken=False, city_name="双湾市"):
        previous = self.epoch
        result = self.call("openDocument", path=str(path))
        self.epoch = self.wait("documentOpening")["documentEpoch"]
        assert self.epoch > previous
        if broken:
            error = self.wait("documentOpenFailed", documentEpoch=self.epoch)
            assert error["category"] == "input" and error["message"]
            state = self.snapshot()
            assert not state["hasDocument"] and not state["busy"]
            assert error["exceptionType"] == "MapFileError"
            self.record("open", "invalid", reason=error["exceptionMessage"])
            return
        assert result["started"], path
        self.wait("meta", documentEpoch=self.epoch, source="open")
        state = self.snapshot()
        assert state["hasDocument"] and state["documentEpoch"] == self.epoch and not state["busy"]
        assert Path(state["sourceFile"]).samefile(path) and state["cityInfo"]["name"] == city_name
        self.record("open", "loaded", documentEpoch=self.epoch, city=city_name)
        return state

    def start(self, *, recent=()):
        self.call("hello", protocolVersion=1.1)
        state = self.snapshot()
        assert not state["hasDocument"] and not state["busy"] and state["recentFiles"] == list(recent)
        assert self.call("setDiagnostics", enabled=True)["enabled"]
        self.record("open", "empty", documentEpoch=state["documentEpoch"])
        self.open(self.city)

    def close(self):
        try:
            if self.process.poll() is None:
                self.call("close")
            assert self.process.wait(timeout=10) == 0
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()


def daily(engine):
    from verify import check_buildings

    assert engine.snapshot()["layers"]["building"]
    before = engine.png("建筑", 2048)
    engine.call("setLayerVisibility", key="building", enabled=False)
    assert not engine.snapshot()["layers"]["building"]
    check_buildings(before, engine.png("隐藏", 2048))
    engine.record("png", "building", size=2048)
    engine.call("setLayerVisibility", key="building", enabled=True)
    broken = engine.folder / "截断.cmm"
    broken.write_bytes(engine.city.read_bytes()[:256])
    engine.open(broken, broken=True)
    engine.open(engine.city)
    rows = engine.call("getBuildingCatalog")["items"]
    assert len(rows) == 63 and not any(row["id"] == 102 for row in rows)
    assert next(r for r in rows if r["id"] == 101)["memberIds"] == [101, 102]
    item = engine.call("getBuildingSelection", buildingId=103)
    assert item["properties"]["name"] == "双湾医院"
    engine.record("open", "recovered", selected=item["properties"]["name"], rows=len(rows))


def protections(folder, results):
    from xml.etree import ElementTree

    env = dict(os.environ, CSLMM_USER_DATA_DIR=str(folder / "UserData"), CSLMM_NATIVE_DATA_DIR=str(folder / "UserData"),
               XDG_CONFIG_HOME=str(folder / "config"), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
    report = folder / "protected.xml"
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    "--basetemp", folder / "pytest", "--junitxml", report, "--tb=short", "-rs",
                    "tests"], cwd=ROOT, env=env, check=True)
    for case in ElementTree.parse(report).iter("testcase"):
        assert case.find("skipped") is None, case.get("name")
        results.append(dict(group="protection", key=case.get("name"), status="pass"))
    for project in ("cmm-writers", "cs2-export-directory", "winui-progress"):
        subprocess.run(["dotnet", "run", "--project", ROOT / "tests" / project,
                        "--artifacts-path", folder / "build"], cwd=ROOT, env=env, check=True)
        results.append(dict(group="protection", key=project, status="pass"))


def run(task):
    if task == "windows":
        return subprocess.run([sys.executable, "-B", Path(__file__).with_name("windows.py")]).returncode == 0
    start = time.monotonic()
    results = []
    report = dict(task=task, sha256=hashlib.sha256(CITY.read_bytes()).hexdigest(), results=results)
    with tempfile.TemporaryDirectory(prefix="dualbay-") as tmp:
        try:
            if task == "files":
                subprocess.run([sys.executable, "-B", Path(__file__).with_name("verify.py"),
                                "--exports", "--catalog"], check=True)
                results.append(dict(group="cli", key="exports", status="pass"))
                protections(Path(tmp), results)
            else:
                engine = Engine(Path(tmp), results)
                try:
                    engine.start()
                    if task == "daily":
                        daily(engine)
                    else:
                        importlib.import_module(task).run(engine)
                finally:
                    engine.close()
            assert hashlib.sha256(CITY.read_bytes()).hexdigest() == report["sha256"], "主图发生了变化"
        except Exception:
            report["failure"] = traceback.format_exc()
            print(report["failure"], file=sys.stderr)
            log = Path(tmp) / "engine.log"
            if log.exists():
                report["engineLog"] = log.read_text(encoding="utf-8")[-3000:]
    report["seconds"] = round(time.monotonic() - start, 2)
    target = REPORTS / f"{task}.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    passed = sum(item["status"] == "pass" for item in results)
    skipped = sum(item["status"] == "skip" for item in results)
    failed = len(results) - passed - skipped + int("failure" in report)
    print(f"{task}  已验证 {passed} 项，失败 {failed} 项，跳过 {skipped} 项，耗时 {report['seconds']} 秒  {target}", flush=True)
    for item in results:
        if item["status"] != "pass":
            print(f"  {item['status']}  {item['group']}.{item['key']}  {item['reason']}", flush=True)
    return not failed and not skipped


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", nargs="*", default=["daily"], help="ci、all 或 " + " ".join(TASKS))
    args = parser.parse_args()
    if not __debug__:
        parser.error("请关闭 Python 优化")
    ci = args.tasks == ["ci"]
    if ci:
        args.tasks = CI_TASKS
    elif args.tasks == ["all"]:
        args.tasks = TASKS
    if set(args.tasks) - set(TASKS):
        parser.error("未知专项")
    if not CITY.exists():
        subprocess.run([sys.executable, "-B", "-X", "utf8", Path(__file__).with_name("build.py")], check=True)
    REPORTS.mkdir(parents=True, exist_ok=True)
    failures = [task for task in args.tasks if not run(task)]
    if not ci and sys.platform == "win32" and "upgrade" in args.tasks and "windows" not in args.tasks:
        # 全量 Windows 专项已含迁移及重启，单跑升级时只补这两个原生进程。
        if subprocess.run([sys.executable, "-B", Path(__file__).with_name("windows.py"), "upgrade"]).returncode:
            failures.append("windows-upgrade")
    if failures:
        sys.exit("未通过 " + ", ".join(failures))
