"""固定制图修订，在工作线程生成 PNG，回到队列线程交付。"""
from concurrent.futures import Future
from contextlib import closing
import logging
from pathlib import Path
import tempfile


class ExportJob:
    def __init__(self, state, target, long_edge, aa):
        self.identity = state.document_epoch, state.revision
        self.target = str(target)
        self.long_edge = long_edge
        self.aa = aa
        self._temporary = None
        self.pinned = state.pin_export()
        self.result = Future()
        self.result.add_done_callback(self._release_pin)

    @property
    def ready(self):
        return self.pinned is None or self.pinned.done()

    def _release_pin(self, future):
        if future.cancelled():
            self.pinned.cancel()
        self.pinned = None

    def cancel(self):
        self.result.cancel()

    def render(self, check_cancel):
        from ..artwork import render_artwork
        from ..export import export_png

        pinned = self.pinned
        if pinned is None or self.result.cancelled():
            return
        snapshot = pinned.result()
        with closing(render_artwork(snapshot, long_edge=self.long_edge, aa=self.aa)) as image:
            check_cancel()
            parent = Path(self.target).parent
            parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=parent, prefix=".csl-artwork-", suffix=".png",
                                             delete=False) as staged:
                self._temporary = Path(staged.name)
            export_png(image, str(self._temporary))

    def finish(self, error):
        try:
            if not self.result.set_running_or_notify_cancel():
                return
            if error is None:
                try:
                    self._temporary.replace(self.target)
                except OSError as exc:
                    error = exc
                else:
                    self._temporary = None
            if error is None:
                self.result.set_result(self.target)
            else:
                self.result.set_exception(error)
        finally:
            self._cleanup()

    def discard(self):
        self.cancel()
        self._cleanup()

    def _cleanup(self):
        if self._temporary is not None:
            try:
                self._temporary.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).exception("Cannot clean up %s", self._temporary)
            else:
                self._temporary = None


def create_export(state, target, *, long_edge=None, aa=1, check_target, busy, flush):
    from ..artwork import MAX_EDGE

    check_target(target)
    if long_edge is not None and (type(long_edge) is not int or not 1 <= long_edge <= MAX_EDGE):
        raise ValueError("Invalid artwork output long edge")
    if type(aa) is not int or aa not in (1, 2, 4):
        raise ValueError("Invalid artwork output AA")
    if busy:
        raise RuntimeError("Another document task is running")
    flush()
    return ExportJob(state, target, long_edge, aa)


def export_city_artwork(params, draft, export_artwork, epoch, event):
    if draft is None:
        raise RuntimeError("No city draft is active")
    if params.get("expectedRevision", draft["revision"]) != draft["revision"]:
        raise RuntimeError("The city draft has changed; export its latest revision")
    result = export_artwork(params["target"], long_edge=params.get("longEdge"), aa=params.get("aa", 1))
    document_epoch = epoch()
    metadata = {"documentEpoch": document_epoch}
    if "requestId" in params:
        metadata.update(requestId=params["requestId"], context=draft["job"].get("kind", "normal"),
                        format="PNG", target=params["target"])

    def completed(future):
        if epoch() != document_epoch:
            return
        if future.cancelled() or future.exception() is not None:
            message = "Export cancelled" if future.cancelled() else str(future.exception())
            event("artworkExportFailed", {**metadata, "category": "export", "message": message})
        else:
            event("artworkExported", {**metadata, "path": future.result()})

    result.add_done_callback(completed)
    return {"started": True}
