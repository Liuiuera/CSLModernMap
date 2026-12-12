"""城市和公交制图的编辑会话与底图准备。"""
from copy import deepcopy
from functools import partial
from time import perf_counter

from ..artwork import ArtworkState
from ..poi_profiles import patch_poi_profile
from .artwork_config import Config
from .artwork_delivery import Delivery
from .artwork_export import create_export, export_city_artwork
from .artwork_queue import ArtworkQueue, invalidate_artwork_cache


_EDIT = ("beginCityArtwork", "refreshCityArtwork", "updateCityArtwork",
         "previewCityArtworkTheme", "setDraftPoiPolicy")


class ArtworkEditor:
    def __init__(self, backend, scheduler, epoch, output, event, warnings, *,
                 start, restore_scene, dispatch, check_target, rmg_busy):
        self.backend = backend
        self.scheduler = scheduler
        self.epoch = epoch
        self.event = event
        self.warnings = warnings
        self.start = start
        self.restore_scene = restore_scene
        self.dispatch = dispatch
        self.check_target = check_target
        self.scene = self.draft = self.timer = None
        self.waiting = {}
        self.state = ArtworkState(epoch())
        self.config = Config(backend, epoch, output)
        self.delivery = Delivery(self.state, lambda: self.draft, event, warnings)
        self.queue = ArtworkQueue(backend, scheduler, self.state, self.delivery.progress,
                                  self.delivery.ready, self.delivery.failure, rmg_busy,
                                  lambda: self.draft is not None)

    def commands(self):
        return {
            **{method: partial(self.edit, method) for method in _EDIT},
            "getCityArtworkGeometry": self.config.geometry,
            "getCityArtworkCloseup": lambda p: self.config.closeup(p, self.draft),
            "getArtworkPreferences": lambda p: self.backend.artwork_preferences(p["kind"]),
            "getCityArtworkState": lambda _: self.status(),
            "getCityArtworkSnapshot": self.snapshot,
            "commitCityArtwork": self.commit,
            "restoreCityArtworkPreview": self.restore,
            "leaveCityArtwork": self.leave,
            "getArtworkDiagnostics": self.delivery.diagnostics,
            "artworkPresented": lambda p: self.delivery.acknowledge(p, self.queue.started),
            "exportCityArtwork": lambda p: export_city_artwork(p, self.draft, self.export, self.epoch, self.event),
        }

    def status(self):
        return self.config.state(self.draft, self.state, self.warnings)

    def snapshot(self, params):
        snapshot = self.state.snapshot
        if self.draft and snapshot and snapshot.identity == (self.epoch(), params["artworkRevision"]):
            return snapshot.to_dict()

    def _previous(self, method, params):
        if method == "beginCityArtwork":
            if self.scene is None:
                raise RuntimeError("Start the map preview before entering the editor")
            return None
        draft = self.draft
        if draft is None:
            raise RuntimeError("No city draft is active")
        if params.get("expectedRevision", draft["revision"]) != draft["revision"]:
            raise RuntimeError("The city draft has changed; refresh its configuration")
        if method == "previewCityArtworkTheme" and "data" not in params:
            raise ValueError("Missing editor theme data")
        if method == "setDraftPoiPolicy":
            job = draft["job"]
            profile = patch_poi_profile(deepcopy(job["poi_profile"]), params["changes"])
            return {**draft, "job": {**job, "poi_profile": profile}}
        return draft

    def edit(self, method, params):
        operation = params.get("operationId")
        if operation is not None and (type(operation) is not int or operation <= 0):
            raise ValueError("Invalid artwork operation identity")
        previous = self._previous(method, params)
        config, rotation, job, layout = self.config.build(params, previous)
        if method in ("beginCityArtwork", "updateCityArtwork"):
            self.config.save(config, rotation, job)
        draft = dict(previous) if previous is not None else {
            "epoch": self.epoch(), "waiting": False, "incremental": params.get("incremental") is True}
        draft.update(params=config, rotation=rotation, job=job, layout=layout,
                     started=perf_counter(), kind="initial" if previous is None else "update",
                     operationId=operation, revision=0)
        if method == "previewCityArtworkTheme":
            draft["themeId"] = job["style"]
            draft["themeData"] = deepcopy(job["ui"]["style_overrides"][job["style"]])
        if draft["waiting"]:
            draft["baseWaitStarted"] = draft["started"]
        self.draft = draft
        self._cancel_timer()
        if previous is not None and params.get("debounce") is True:
            epoch, revision = self.state.request()
            draft.update(revision=revision, waiting=False)
            self.timer = self.scheduler().call_later(350, self._scheduled)
            return {"started": False, "scheduled": True, "documentEpoch": epoch, "artworkRevision": revision}
        try:
            result = self.start()
            return self.status() if method == "setDraftPoiPolicy" else result
        except Exception as exc:
            draft["waiting"] = False
            self.state.fail((self.epoch(), self.state.revision), str(exc))
            raise

    def _cancel_timer(self):
        if self.timer is not None:
            self.scheduler().cancel(self.timer)
            self.timer = None

    def _scheduled(self):
        self.timer = None
        self._resume(self.draft)

    def _flush(self):
        if self.timer is not None:
            self._cancel_timer()
            self._scheduled()

    def _resume(self, draft, *, refresh=False):
        try:
            if refresh:
                if not draft["waiting"]:
                    draft["revision"] = 0
                self.start()
            else:
                self.start(draft)
        except Exception as exc:
            identity = self.epoch(), draft.get("revision", 0)
            self.waiting.pop(identity, None)
            self.state.fail((self.epoch(), self.state.revision) if refresh else identity, str(exc))
            if draft is self.draft:
                draft["waiting"] = False
                self.delivery.failure(identity, draft, exc)

    def scene_ready(self):
        current_waiting = any(item is self.draft for item in self.waiting.values())
        for identity, draft in list(self.waiting.items()):
            if draft is self.draft or self.state.is_pinned(identity):
                self._resume(draft)
            else:
                del self.waiting[identity]
        if self.draft is not None and not current_waiting and self.timer is None:
            self._resume(self.draft, refresh=True)

    def prepare(self, draft, callbacks, needs_rebuild):
        from ..city_artwork import required_sources
        from ..terrain import resolve_terrain_config

        if draft["epoch"] != self.epoch():
            self.draft = None
            return {"started": False}
        if not draft["revision"]:
            draft["revision"] = self.state.request()[1]
        identity = self.epoch(), draft["revision"]
        if self.scene is None or self.scene[0] != identity[0]:
            raise RuntimeError("The preview does not belong to the current document")
        bundle = self.scene[1]
        job = draft["job"].copy()
        ui = job["ui"]
        style = ui["style_overrides"][job["style"]]
        terrain = resolve_terrain_config(style.get("terrain", {}), ui.get("terrain"))
        required = set() if job.get("kind") == "transit" else set(required_sources(job["layers"], terrain["mode"]))
        available = set(bundle.manifest["sources"])
        if bundle.manifest.get("surfaceFields", {}).get("builtArea"):
            available.add("builtArea")
        operation = draft.get("operationId")
        if required and (required - available or needs_rebuild(bundle, required, draft)):
            if not draft["waiting"]:
                draft["baseWaitStarted"] = perf_counter()
            draft["waiting"] = True
            self.waiting[identity] = draft
            self.delivery.progress(identity, operation, "waitingBase", None)
            compiling = self.backend._preview_compile_thread
            if compiling is None or not compiling.is_alive():
                if not self.backend.compile_preview_scene(callbacks, self.config.render_theme(draft)):
                    raise RuntimeError("Required editor base sources could not be prepared")
            return {"started": False, "waiting": True}

        binding = {"sceneId": bundle.scene_id, "revision": bundle.revision}
        job["_preview_binding"] = binding
        elapsed = perf_counter() - draft["baseWaitStarted"] if draft["waiting"] else 0
        self.waiting.pop(identity, None)
        self.queue.submit(job, draft=True, identity=identity, layout=draft["layout"], operation={
            "operationId": operation, "baseWaitSeconds": elapsed, "operationKind": draft["kind"]})
        self.queue.started[identity] = draft["started"]
        draft["waiting"] = False
        revision = {"documentEpoch": identity[0], "artworkRevision": identity[1]}
        self.event("artworkRequested", {**revision, "operationId": operation, **binding})
        return {"started": True, **revision}

    def export(self, target, *, long_edge=None, aa=1):
        task = create_export(self.state, target, long_edge=long_edge, aa=aa,
                             check_target=self.check_target, flush=self._flush,
                             busy=not self.queue.active and (self.backend.busy or self.backend.local_render_active))
        return self.queue.enqueue_export(task)

    def commit(self, params):
        if self.draft is None:
            raise RuntimeError("No city draft is active")
        theme = params.get("themeDraft")
        result = {"saved": False}
        if theme is not None:
            fields = ("theme", "data", "new", "baseTheme", "settingsRevision", "importToken", "name")
            values = {key: theme[key] for key in fields if key in theme}
            result = self.dispatch("commitThemeDraft", {**values, "artwork": True, "documentEpoch": self.epoch()})
            if not result["saved"]:
                return result
        if self.draft["job"]["kind"] == "transit":
            transit = self.dispatch("saveDraftTransitOptions", params)
            if theme is None:
                return transit
        return result

    def restore(self, params):
        if self.draft is None:
            raise RuntimeError("No city draft is active")
        bundle = getattr(self.backend, "_preview_bundle", None)
        if bundle is None or getattr(self.backend, "_preview_bundle_session", None) is not self.backend.session:
            raise RuntimeError("The city draft preview is no longer available")
        self.restore_scene(bundle, self.backend._preview_server.manifest_url)
        return {"restored": True}

    def leave(self, params):
        self._cancel_timer()
        self.draft = None
        self.waiting = {key: value for key, value in self.waiting.items() if self.state.is_pinned(key)}
        if self.backend.session is not None:
            invalidate_artwork_cache(self.backend.session)
        self.state.request()
        self.state.snapshot = self.state.presented = None
        self.delivery.details = {}
        self.queue.retain_started()
        return {"left": True}

    def cancel(self):
        self._cancel_timer()
        self.waiting.clear()
        self.queue.cancel()
        if self.draft is not None:
            self.draft["waiting"] = False
            self.event("artworkFailed", {"documentEpoch": self.epoch(), "artworkRevision": self.state.revision,
                                         "message": "Artwork task cancelled"})

    def reset(self):
        self.draft = self.scene = None
        self.cancel()

    def close(self):
        self._cancel_timer()
        self.queue.close()
