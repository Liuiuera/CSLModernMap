from math import sqrt


def apply_timing(model, station_objects, trip, traversals, edges, offsets):
    walk_rate = model["walkSecondsPerMeter"]
    legs = trip["legs"] = [leg for leg in trip["legs"] if leg["mode"] == "ride" or leg["distanceM"] > 0]
    for side, meters in enumerate(offsets):
        if not meters:
            continue
        trip["walkingDistanceM"] += meters
        leg = legs[-1 if side else 0] if legs else None
        if leg and leg["mode"] == "walk":
            leg["distanceM"] += meters
        else:
            index = len(traversals) if side else 0
            kind = ("egress" if side else "access") if trip["boardings"] else "walking-only"
            walk = dict(mode="walk", name="", stops=0, distanceM=meters, traversalStart=index,
                        traversalEnd=index, walkKind=kind)
            legs.insert(len(legs) if side else 0, walk)
    owners = {stop: station for station, obj in station_objects.items() for stop in obj["platforms"]}
    total = weighted_walk = 0.0
    complete = True
    last_stop = None
    for index, leg in enumerate(legs):
        if leg["mode"] == "walk":
            if leg["walkKind"] != "transfer":
                seconds = leg["distanceM"] * walk_rate
                total += seconds
                weighted_walk += seconds
            continue
        vehicle = model["vehicles"].get(leg["transitKind"])
        if vehicle:
            kmh, accel, brake, dwell, wait, factor = vehicle
            speed = kmh / 3.6
            ramps = speed**2 / (2*accel) + speed**2 / (2*brake)
            elapsed = 0.0
            leg["stopSequence"][0]["elapsedSeconds"] = 0
            for i, part in enumerate(traversals[leg["traversalStart"]:leg["traversalEnd"]]):
                distance = edges[part["edgeId"]]["lengthM"]
                running = (speed/accel + speed/brake + (distance-ramps)/speed if distance >= ramps
                           else sqrt(2*distance*(accel+brake)/(accel*brake)))
                elapsed += factor*running + (dwell if i else 0)
                leg["stopSequence"][i+1]["elapsedSeconds"] = elapsed
            total += elapsed + wait
        else:
            wait = None
            complete = False
        first = leg["stopSequence"][0]["stopId"]
        if last_stop is not None:
            prev = legs[index-1]
            meters = prev["distanceM"] if prev.get("walkKind") == "transfer" else 0
            same = last_stop == first or (first in owners and owners.get(last_stop) == owners[first])
            seconds = model["stationTransferSeconds"] if same else max(model["minimumTransferMeters"], meters)*walk_rate
            leg["transfer"] = dict(sameStation=same, walkingDistanceM=meters, walkingSeconds=seconds,
                                   durationSeconds=seconds + wait if wait is not None else None)
            total += seconds
            if not same:
                weighted_walk += seconds
        last_stop = leg["stopSequence"][-1]["stopId"]
    return (total if complete else None), weighted_walk
