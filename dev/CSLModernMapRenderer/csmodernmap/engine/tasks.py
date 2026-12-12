"""桌面渲染任务的占用、取消与退出清理。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading

from ..task_error import TaskFailure, capture_error


def initialize(backend):
    backend._busy = False
    backend._local_render_thread = None
    backend._local_png_active = False
    backend._web_export_thread = None
    backend._artwork_queue = None
    backend._file_job = None
    backend._preview_image_jobs = set()
    backend._rmp_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="winui-rmp")
    backend._rmp_future = backend._rmp_stop = None


def local_render_active(backend):
    thread = backend._local_render_thread
    return backend._rmp_future is not None or (thread is not None and thread.is_alive())


def begin_render(backend, thread, *, file_job=None, artwork=None):
    backend._file_job = file_job
    backend._artwork_queue = artwork
    if file_job is not None and file_job.extension == "html":
        backend._export_cancelled = file_job.stop
        backend._web_export_thread = thread
    else:
        backend._local_render_thread = thread
        backend._local_png_active = True
    backend._busy = True
    backend._emit("busy", True)


def finish_render(backend, *, notify=True):
    backend._file_job = backend._artwork_queue = None
    backend._local_render_thread = backend._web_export_thread = None
    backend._local_png_active = backend._busy = False
    if notify:
        backend._emit("busy", False)


def _stop_project(backend):
    future = backend._rmp_future
    if future is None:
        return False
    stop = backend._rmp_stop
    backend._rmp_future = backend._rmp_stop = None
    backend._busy = False
    stop.set()
    future.cancel()
    return True


def cancel_rmp_generation(backend):
    if _stop_project(backend):
        backend._emit("busy", False)


def generate_rmp_in_engine(backend, job, callbacks=None):
    from ..rmp_generation import generate_rmp

    if not backend.source_file or backend.document is None or backend.busy or backend.local_render_active:
        return False
    if callbacks is not None:
        backend._callbacks = callbacks
    on_progress = backend._callbacks.get("progress")
    stop = backend._rmp_stop = threading.Event()
    backend._busy = True
    backend._emit("busy", True)

    def progress(fraction, message):
        if on_progress is not None:
            backend._post(lambda: on_progress(fraction * 100, message) if not stop.is_set() else None)

    def finish(future):
        # 取消后可以立即重试，旧任务的完成通知不能结束新任务。
        if future is not backend._rmp_future:
            return
        backend._rmp_future = backend._rmp_stop = None
        backend._busy = False
        try:
            result = future.result()
        except Exception as error:
            details = capture_error(error, stage="metro", input_error=isinstance(error, ValueError))
            backend._emit("error", TaskFailure(details))
        else:
            backend.last_rmp_snapshot = result
            backend.last_diagnostics = {"stats": {"transit_layout": result["diagnostics"]}}
            backend._emit("rmp_done")
        backend._emit("busy", False)

    task = backend._rmp_executor.submit(generate_rmp, backend.document, deepcopy(job["opts"]),
                                        session=backend.session, progress=progress, cancelled=stop.is_set)
    backend._rmp_future = task
    task.add_done_callback(lambda done: backend._post(lambda: finish(done)))
    return True


def cancel_export(backend):
    if backend._file_job is not None:
        backend._file_job.stop.set()


def cancel_render(backend):
    # 文件和制图到实际交付时才释放占用，RMP 可立即重新排队。
    if backend._file_job is not None:
        backend.cancel_export()
    elif backend._artwork_queue is not None:
        backend._artwork_queue.cancel()
    elif backend._rmp_future is not None:
        backend.cancel_rmp_generation()
    else:
        return False
    return True


def cancel(backend):
    if not cancel_render(backend):
        backend.cancel_document_open()
        backend.invalidate_preview_compile()
        backend._emit("busy", False)


def close(backend):
    _stop_project(backend)
    backend._rmp_executor.shutdown(wait=False, cancel_futures=True)
    backend._pending_preview = None
    backend.cancel_document_open()
    if backend._file_job is not None:
        backend._file_job.discard()
        finish_render(backend, notify=False)
    elif backend._artwork_queue is not None:
        backend._artwork_queue.close()
    elif backend._local_png_active:
        backend._local_render_thread.join()
        finish_render(backend, notify=False)
    for task in backend._preview_image_jobs:
        task.discard()
    backend._preview_image_jobs.clear()
    backend.save_settings_now()
    backend.invalidate_preview_compile()
    backend._preview_server.close()
