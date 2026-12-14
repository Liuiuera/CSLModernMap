"""当前城市的建造顺序与回放资源。"""
from ..city_growth import GrowthIndex


class Growth:
    def __init__(self, backend):
        self.backend = backend

    def commands(self):
        return {
            "getCityGrowth": self.available,
            "prepareCityGrowth": self.prepare,
            "cityGrowthProgress": self.progress,
            "cancelCityGrowth": self.cancel,
        }

    def _session(self):
        session = self.backend.session
        if session is None:
            raise ValueError("No open city")
        return session

    def available(self, params):
        return {"available": GrowthIndex.for_session(self._session()).available}

    def prepare(self, params):
        session = self._session()
        if not GrowthIndex.for_session(session).available:
            raise ValueError("This city has no construction order")
        server = self.backend._preview_server
        base_url = server.base_url
        replay = server.growth_replay
        job = replay.prepare(session)
        return {"job": job, **replay.status(job, base_url)}

    def progress(self, params):
        self._session()
        server = self.backend._preview_server
        return server.growth_replay.status(params["job"], server.base_url)

    def cancel(self, params):
        self._session()
        self.backend._preview_server.growth_replay.cancel(params["job"])
        return {}
