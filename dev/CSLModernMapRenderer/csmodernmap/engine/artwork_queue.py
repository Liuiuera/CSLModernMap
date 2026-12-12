"""制图布局和 PNG 共用一条工作队列，修订和文件都在调度线程提交。"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import threading
import time

from . import tasks
from .artwork_export import ExportJob


def invalidate_artwork_cache(session):
    for service in ('city.artwork.draft', 'city.artwork.label-placement',
                    'transit.artwork.base', 'transit.artwork.symbols'):
        session.service_cache.invalidate(service)


@dataclass(eq=False)
class LayoutJob:
    identity: tuple[int, int]
    job: dict
    session: object
    layout: object
    draft: bool
    operation: dict

    def build(self, progress, diagnostics, started):
        from ..artwork import artwork_mapping
        from ..city_artwork import build_city_artwork
        from ..transit_artwork import build_transit_artwork

        with artwork_mapping(self.job) as job:
            build = build_city_artwork if job['kind'] == 'normal' else build_transit_artwork
            options = {'draft': True} if self.draft else {}
            begin = time.perf_counter()
            snapshot = build(job, self.session.document, session=self.session, layout=self.layout,
                             document_epoch=self.identity[0], revision=self.identity[1],
                             diagnostics=diagnostics, progress=progress, **options)
            requested = started[self.identity]
            diagnostics['request'] = {'waitSeconds': begin - requested,
                                      'readySeconds': time.perf_counter() - requested, **self.operation}
            return snapshot


class ArtworkQueue:
    def __init__(self, backend, scheduler, state, progress, on_ready, on_failure, rmg_busy, has_draft):
        self.backend = backend
        self.scheduler = scheduler
        self.state = state
        self.progress = progress
        self.on_ready = on_ready
        self.on_failure = on_failure
        self.rmg_busy = rmg_busy
        self.has_draft = has_draft
        self.started = {}
        self.pending: list[LayoutJob | ExportJob] = []
        self.active = False
        self._running = None
        self._stop = threading.Event()
        self._preview = None

    @property
    def _current(self):
        return self.state.document_epoch, self.state.revision

    def retain_started(self):
        live = {task.identity for task in self.pending if isinstance(task, LayoutJob)}
        if isinstance(self._running, LayoutJob):
            live.add(self._running.identity)
        for identity in self.started.keys() - live:
            del self.started[identity]

    def submit(self, job, *, sizing=None, draft=False, operation=None, identity=None, layout=None):
        from ..artwork import artwork_layout, freeze_mapping

        backend = self.backend
        if self.active and self._stop.is_set():
            raise RuntimeError('Artwork cancellation is still completing')
        if backend.session is None or backend.session.document is not backend.document:
            raise RuntimeError('Artwork requires the current document session')
        if not self.active and (backend.busy or backend.local_render_active or self.rmg_busy()):
            raise RuntimeError('Another document task is running')
        if sizing is not None:
            raise ValueError('Reference length overrides are retired; use elementScale')

        frozen = copy.deepcopy(job)
        kind = frozen.setdefault('kind', 'normal')
        layout = layout or artwork_layout(frozen, kind)
        ui, stem = frozen['ui'], frozen['style']
        frozen['elementScale'] = ui['elementScale'] = layout.derive_params['elementScale']
        if stem not in ui['style_overrides']:
            from ..gui_render_worker import _load_ui_style
            ui['style_overrides'][stem] = _load_ui_style(ui, stem).data
        freeze_mapping(frozen)

        if identity is None:
            identity = self.state.request()
        self.pending = [task for task in self.pending
                        if isinstance(task, ExportJob) or self.state.is_pinned(task.identity)]
        self.retain_started()
        self.started[identity] = time.perf_counter()
        self.pending.append(LayoutJob(identity, frozen, backend.session, layout, draft,
                                      copy.deepcopy(operation or {})))
        self._advance()
        return identity

    def enqueue_export(self, task):
        self.pending.append(task)
        if not task.ready:
            # 底图准备失败时可能根本没有布局工作线程来唤醒队列。
            task.pinned.add_done_callback(lambda _: self.scheduler().call_soon(self._advance))
        self._advance()
        return task.result

    def cancel(self):
        self._stop.set()
        self.state.cancel_exports()
        self.state.fail(self._current, 'Artwork task cancelled')
        for task in self.pending:
            if isinstance(task, ExportJob):
                task.cancel()
        self.pending.clear()
        self.retain_started()
        if isinstance(self._running, ExportJob):
            self._running.cancel()

    def close(self):
        self.cancel()
        if self.active:
            # 退出后调度线程不再保证执行已排队的提交回调。
            self.backend._local_render_thread.join()
            if isinstance(self._running, ExportJob):
                self._running.discard()
            self._running = None
            self.started.clear()
            self._release(resume=False)

    def _release(self, *, resume):
        self.active = False
        self._preview = None
        backend = self.backend
        tasks.finish_render(backend, notify=resume)
        if resume:
            backend.resume_preview_compile()

    def _superseded(self, task):
        return task.identity != self._current and not self.state.is_pinned(task.identity)

    def _take_ready(self):
        for task in list(self.pending):
            if isinstance(task, ExportJob):
                # 等底图的导出不能阻塞自己的布局，也不能暂停底图编译。
                if not task.ready:
                    continue
                self.pending.remove(task)
                pinned = task.pinned
                if pinned is None or pinned.cancelled():
                    task.discard()
                    continue
                error = pinned.exception()
                if error is not None:
                    task.finish(error)
                    continue
            else:
                self.pending.remove(task)
                if self._superseded(task):
                    self.started.pop(task.identity, None)
                    continue
            return task

    def _advance(self):
        if self._running is not None:
            return
        task = self._take_ready()
        if task is None:
            if self.active:
                self._release(resume=True)
            return
        self._running = task
        backend = self.backend
        session = task.session if isinstance(task, LayoutJob) else backend.session
        if not self.active:
            self._stop = threading.Event()
            self._preview = backend.suspend_preview_compile()
        thread = threading.Thread(target=self._run, args=(task, session, self._stop),
                                  name='winui-artwork', daemon=True)
        if self.active:
            backend._local_render_thread = thread
        else:
            self.active = True
            tasks.begin_render(backend, thread, artwork=self)
        thread.start()

    def _run(self, task, session, stop):
        def check_cancel():
            if stop.is_set() or session is not self.backend.session:
                raise RuntimeError('Artwork task cancelled or document changed')
            if isinstance(task, LayoutJob) and self._superseded(task):
                raise RuntimeError('Artwork layout superseded')

        def progress(percent, message, stage='layout'):
            check_cancel()
            if task.draft:
                def notify():
                    if not stop.is_set() and session is self.backend.session:
                        self.progress(task.identity, task.operation.get('operationId'), stage, percent, message)
                self.scheduler().call_soon(notify)

        progress.supports_stage_progress = True
        snapshot, error, diagnostics = None, None, {}
        try:
            while self._preview is not None and self._preview.is_alive():
                check_cancel()
                self._preview.join(.05)
            check_cancel()
            if isinstance(task, LayoutJob):
                snapshot = task.build(progress, diagnostics, self.started)
            else:
                task.render(check_cancel)
            check_cancel()
        except Exception as exc:
            error = exc
        self.scheduler().call_soon(lambda: self._finish(task, snapshot, diagnostics, error))

    def _finish(self, task, snapshot, diagnostics, error):
        if self._running is not task:
            return
        deliver = not self._stop.is_set() and task.identity[0] == self.state.document_epoch
        try:
            if isinstance(task, ExportJob):
                if deliver:
                    task.finish(error)
                else:
                    task.discard()
            elif deliver:
                previous = self.state.snapshot
                if error is not None:
                    if self.state.fail(task.identity, str(error)) and task.draft and self.has_draft():
                        self.on_failure(task.identity, task.operation, str(error))
                elif self.state.accept(snapshot):
                    binding = task.job['_preview_binding'] if task.draft else None
                    self.on_ready(snapshot, previous, task.operation, diagnostics, binding)
        finally:
            if isinstance(task, LayoutJob):
                if not deliver or error is not None or task.identity != self._current:
                    self.started.pop(task.identity, None)
                if task.draft and not self.has_draft():
                    invalidate_artwork_cache(task.session)
            self._running = None
            self._advance()
