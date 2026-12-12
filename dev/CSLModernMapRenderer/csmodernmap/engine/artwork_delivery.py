"""制图进度、增量快照和 Viewer 呈现回执。"""
from copy import deepcopy
from time import perf_counter


def _payload(snapshot, previous, incremental):
    payload = snapshot.to_dict()
    if incremental:
        # 仅可引用客户端已确认的资源。正式出图仍持有完整快照。
        base = previous.to_dict()
        payload["baseRevision"] = base["revision"]
        payload["resources"] = {key: value for key, value in payload["resources"].items()
                                if key not in base["resources"]}
        if payload["objects"] == base["objects"]:
            del payload["objects"]
    return payload


class Delivery:
    def __init__(self, state, draft, event, warnings):
        self.state = state
        self.draft = draft
        self.event = event
        self.warnings = warnings
        self.details = {}

    def progress(self, identity, operation_id, stage, percent, message=None):
        draft = self.draft()
        if (identity != (self.state.document_epoch, self.state.revision) or draft is None
                or draft.get("operationId", operation_id) != operation_id):
            return
        data = {"documentEpoch": identity[0], "artworkRevision": identity[1],
                "operationId": operation_id, "stage": stage, "percent": percent}
        if message is not None:
            data["message"] = str(message)
        self.event("artworkProgress", data)

    def failure(self, identity, operation, message):
        self.event("artworkFailed", {"documentEpoch": identity[0], "artworkRevision": identity[1],
                                     "operationId": operation.get("operationId"), "message": str(message)})

    def ready(self, snapshot, previous, operation, diagnostics, binding):
        self.details = diagnostics
        draft = self.draft()
        if binding is None or draft is None:
            return
        operation_id = operation.get("operationId")
        self.progress(snapshot.identity, operation_id, "delivering", 0)
        started = perf_counter()
        incremental = draft.get("incremental") and previous is not None and self.state.presented == previous.identity
        payload = _payload(snapshot, previous, incremental)
        diagnostics["delivery"] = {"payloadDictMs": (perf_counter() - started) * 1000,
                                   "artworkBytes": len(snapshot._encoded)}
        sent = perf_counter()
        self.progress(snapshot.identity, operation_id, "delivering", 100)
        fields = ("timings", "request", "payload", "delivery", "reusedLayout")
        self.event("artworkReady", {"artwork": payload, "warnings": self.warnings(),
                                    "operationId": operation_id,
                                    "diagnostics": {k: diagnostics[k] for k in fields if k in diagnostics},
                                    **binding})
        diagnostics["delivery"]["emitMs"] = (perf_counter() - sent) * 1000

    def acknowledge(self, params, started):
        identity = params["documentEpoch"], params["artworkRevision"]
        expected = self.details.get("request", {}).get("operationId")
        actual = params.get("operationId")
        if actual is not None and expected is not None and actual != expected:
            return {"accepted": False}
        accepted = self.state.acknowledge(identity)
        if accepted and identity in started:
            self.details["presentation"] = {
                "requestToPresentedSeconds": perf_counter() - started.pop(identity),
                "operationId": actual, "operationKind": params.get("operationKind"),
                "viewer": params.get("performance"), "hostElapsedMs": params.get("hostElapsedMs"),
                "hostDelivery": params.get("hostDelivery"),
            }
        return {"accepted": accepted}

    def diagnostics(self, params):
        return {"status": self.state.status, "details": deepcopy(self.details)}
