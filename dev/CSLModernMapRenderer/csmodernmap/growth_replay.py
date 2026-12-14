"""Prepare stage-specific line splits once for the open city."""
import gzip
import secrets
import threading

from .city_growth import GROWTH_LAYERS, GrowthIndex
from .preview_geojson import _growth_street_features, _rail_features, _json_bytes


def compile_replay(session, progress, check):
    check()
    progress(0, "railway")
    index = GrowthIndex.for_session(session)
    rails = list(_rail_features(session.document, index.segments))
    check()
    progress(50, "labels")
    lines = {"railway": rails, "labels": list(_growth_street_features(session))}
    check()
    return gzip.compress(_json_bytes(lines), compresslevel=1)


class GrowthReplay:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = self.job = self.payload = None

    def reset(self):
        with self.lock:
            self.session = self.job = self.payload = None

    def cancel(self, job_id):
        with self.lock:
            if self.job and self.job["id"] == job_id and self.payload is None:
                self.job = None

    def prepare(self, session):
        with self.lock:
            if self.session is not session:
                self.session, self.job, self.payload = session, None, None
            if self.job and "error" not in self.job:
                return self.job["id"]
            job = self.job = {"id": secrets.token_hex(12), "progress": 0, "step": "railway"}

        class Cancelled(Exception):
            pass

        def check():
            if self.job is not job:
                raise Cancelled()

        def progress(value, step):
            with self.lock:
                job.update(progress=value, step=step)

        def worker():
            try:
                payload = compile_replay(session.for_background_render(), progress, check)
                with self.lock:
                    if self.job is job:
                        self.payload = payload
                        job["progress"] = 100
            except Cancelled:
                pass
            except Exception as error:
                with self.lock:
                    job["error"] = str(error) or type(error).__name__

        threading.Thread(target=worker, name="city-growth-prepare", daemon=True).start()
        return job["id"]

    def status(self, job_id, base_url):
        with self.lock:
            job = self.job
            if not job or job["id"] != job_id:
                return {"cancelled": True}
            if "error" in job:
                raise RuntimeError(job["error"])
            result = {"progress": job["progress"], "step": job["step"]}
            if self.payload is not None:
                result.update(layers=sorted(GROWTH_LAYERS), assets={"lines": base_url + "/growth/" + job_id})
            return result

    def asset(self, token):
        with self.lock:
            if self.job and self.job["id"] == token and self.payload is not None:
                return self.payload, "application/json", "gzip"
