"""逐行 JSON 传输。只有调度线程执行命令和提交后台结果。"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import heapq
import itertools
import json
import sys
import threading
import time
import traceback

from .. import i18n
from ..task_error import error_payload

PROTOCOL_VERSION = 1
_OPERATIONS = {"prepareRmpProject": "metro", "renderMetro": "metro",
               "export": "export", "open": "open", "openDocument": "open"}


class LoopScheduler:
    def __init__(self):
        self._changed = threading.Condition()
        self._ids = itertools.count(1)
        self._deadlines = []
        self._callbacks = {}

    def call_soon(self, callback):
        return self.call_later(0, callback)

    def call_later(self, delay_ms, callback):
        with self._changed:
            token = next(self._ids)
            due = time.monotonic() + max(0, delay_ms) / 1000
            self._callbacks[token] = callback
            heapq.heappush(self._deadlines, (due, token))
            self._changed.notify()
            return token

    def cancel(self, token):
        with self._changed:
            self._callbacks.pop(token, None)
            self._changed.notify()

    def _next(self, wait):
        with self._changed:
            while True:
                timeout = None
                if self._deadlines:
                    due, token = self._deadlines[0]
                    if token not in self._callbacks:
                        heapq.heappop(self._deadlines)
                        continue
                    timeout = due - time.monotonic()
                    if timeout <= 0:
                        heapq.heappop(self._deadlines)
                        return self._callbacks.pop(token)
                if not wait:
                    return None
                self._changed.wait(timeout)

    def pump(self):
        while (callback := self._next(False)) is not None:
            callback()

    def run(self, active):
        while active():
            callback = self._next(True)
            callback()


def hello(params):
    if params.get("protocolVersion") != PROTOCOL_VERSION:
        raise ValueError("incompatible protocol version")
    return {"protocolVersion": PROTOCOL_VERSION, "language": i18n.LANG}


def ui_metadata():
    from ..command_metadata import CANONICAL_IDS, COMMANDS
    from ..ui_palette import DARK, LIGHT

    return {
        "language": i18n.LANG, "languages": list(i18n.AVAILABLE_LANGS),
        "appearancePalettes": {"light": dict(LIGHT.colors), "dark": dict(DARK.colors)},
        "actions": CANONICAL_IDS,
        "commands": {key: {"label": i18n.tr(row["label_key"]), "shortcut": row["shortcut"]}
                     for key, row in COMMANDS.items()},
    }


def _failure(frame, exc, epoch):
    method = str(frame.get("method", ""))
    params = frame.get("params")
    context = {"rpcId": frame.get("id"), "documentEpoch": epoch}
    if isinstance(params, dict):
        context.update({k: params[k] for k in ("requestId", "documentEpoch", "context", "format", "target")
                        if k in params})
        if "documentEpoch" in params:
            context["currentDocumentEpoch"] = epoch
    diagnostic = error_payload(exc, operation=_OPERATIONS.get(method, "operation"), stage=method, **context)
    return {"code": type(exc).__name__, **diagnostic}


class JsonLines:
    def __init__(self, source, sink, scheduler):
        self.source = source
        self.sink = sink
        self.scheduler = scheduler
        self._lock = threading.Lock()
        self.closed = False
        self.disconnected = False

    def stop(self):
        self.closed = True

    def send(self, frame):
        with self._lock:
            if self.disconnected:
                return
            try:
                self.sink.write(json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n")
                self.sink.flush()
            except OSError as exc:
                # Windows 关闭重定向管道后也可能返回 EINVAL。
                if exc.errno not in (errno.EPIPE, errno.EINVAL):
                    raise
                self.disconnected = True
                self.scheduler.call_soon(self.stop)

    def event(self, name, payload):
        self.send({"event": name, "payload": payload})

    def handle(self, frame, dispatch, epoch):
        reply = {"id": frame.get("id")}
        try:
            params = frame.get("params", {})
            if not isinstance(reply["id"], (str, int)) or not isinstance(params, dict):
                raise ValueError("invalid request frame")
            reply["result"] = dispatch(str(frame["method"]), params)
            self.send(reply)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            self.send({"id": reply["id"], "error": _failure(frame, exc, epoch())})

    def _read(self, handle):
        try:
            for line in self.source:
                try:
                    request = json.loads(line)
                    if not isinstance(request, dict):
                        raise ValueError("request must be an object")
                except (ValueError, RecursionError) as exc:
                    error = error_payload(exc, stage="readProtocol")
                    self.scheduler.call_soon(lambda e=error: self.event("protocolError", e))
                else:
                    self.scheduler.call_soon(lambda frame=request: handle(frame))
        finally:
            self.scheduler.call_soon(self.stop)

    def serve(self, handle):
        threading.Thread(target=self._read, args=(handle,), daemon=True, name="winui-engine-input").start()
        self.scheduler.run(lambda: not self.closed and not self.disconnected)
        return int(self.disconnected)


@contextmanager
def worker_stdin():
    """避免 Windows 子进程继承 JSON 协议输入管道；引擎读取器保留原流，子进程改接空设备。"""
    if sys.platform != "win32":
        yield
        return

    import ctypes
    import msvcrt
    import os
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    kernel.SetStdHandle.restype = wintypes.BOOL
    stdin_id = wintypes.DWORD(-10)
    original = kernel.GetStdHandle(stdin_id)
    with open(os.devnull, "rb") as child_input:
        handle = msvcrt.get_osfhandle(child_input.fileno())
        if not kernel.SetStdHandle(stdin_id, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            kernel.SetStdHandle(stdin_id, original)
