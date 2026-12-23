"""双湾市路网和客运线路。平面点按 (x, z) 写，第三项为可选的标高。"""
from itertools import pairwise

from shapely.geometry import LineString


def _xyz(point):
    x, z, *height = point
    return dict(x=x, y=height[0] if height else 20, z=z)


def _central_station():
    return dict(
        id=9001, name="SubwayStation", display_name=dict(text="中央站", source="custom"),
        category_id="Assets.NAME[SubwayStation03]", category_name="地铁站", category_locale="zh-HANS",
        height_m=16, base_elevation_m=20, height_source="cs2:render-bounds",
        growth_kind="placed", growth_use="", role="TRANSIT_STATION", build_index=30,
        footprint=dict(points=[dict(x=x, z=z) for x, z in [(-72, 18), (-12, 18), (-12, 70), (-72, 70)]]),
        geometry_source="cs2:structure-container", parent_id=None, child_ids=[], station_id=None,
        source_raw="SubwayStation", service="PublicTransport", sub_service="PublicTransportMetro",
        icls="SubwayStation", sub_building_id=None, parent_building_id=None)


def build_network(part_nodes) -> dict:
    nodes, networks, traffic_segments, stops, lines, routes = [], [], [], [], [], []
    node_ids = {}

    def node(kind, point, mode="GROUND"):
        key = kind, point
        if key not in node_ids:
            ident = len(nodes) + 1
            node_ids[key] = ident
            nodes.append(dict(id=ident, pos=_xyz(point), mode_hint=mode, station_service=None,
                              source_raw="derived" if kind == "STOP_LINE" else ""))
        return node_ids[key]

    def segment(kind, points, name, width, mode, stage):
        record = dict(id=1001 + len(networks), kind=kind, start_id=node(kind, points[0], mode),
                      end_id=node(kind, points[-1], mode), geometry=dict(points=list(map(_xyz, points))),
                      mode=mode, width=width, lane_summary=dict(car_lane_count=0, direction=0),
                      transit_for=None, path_segment_ids=[], platform=False, name=name,
                      display_name="", source_raw=name)
        if kind != "STOP_LINE":
            record.update(build_index=stage, game_name="")
            if stage == 0:
                record["growth_initial"] = True
        networks.append(record)
        return record

    def road(name, *points, level="BRANCH", speed=50, jam=(.1, .1), stage=10, mode="GROUND"):
        one_way = len(jam) == 1
        width, prefab = {"BRANCH": (16, "Small Road"), "MAIN": (24, "Medium Road Divided"),
                         "HIGHWAY": (28, "Two Way Highway")}[level]
        if one_way:
            prefab = "Small Road Oneway"
        record = segment("ROAD", points, prefab, width, mode, stage)
        if name == "站前路":
            record["display_name"] = name
        footprint = LineString([p[:2] for p in points]).buffer(width / 2, cap_style="flat", join_style="mitre")
        mps = speed / 3.6
        record.update(
            level=level, game_name=name, footprint=dict(points=list(footprint.exterior.coords)),
            lane_summary=dict(car_lane_count=len(jam), direction=int(one_way)),
            car_access=dict(forward="allowed", backward="forbidden" if one_way else "allowed",
                            source="cs2-native-lanes-v1"),
            car_speed=dict(forward=mps, backward=None if one_way else mps, unit="m/s",
                           source="cs2-effective-car-lanes-v1"))
        lanes = [dict(lane_index=i, lane_type="Vehicle", position=0 if one_way else (-2, 2)[i],
                      width=3.5, relative_speed=1-v if v >= 0 else -1, speed_limit_mps=mps,
                      congestion=v, data_quality=int(v < 0), direction=("Forward", "Backward")[i])
                 for i, v in enumerate(jam)]
        avg = sum(jam) / len(jam)
        stats = dict(total_lanes=len(lanes), vehicle_lanes=len(lanes), one_way=one_way,
                     highway=level == "HIGHWAY", has_buslane=False, weighted_avg_congestion=avg,
                     weighted_avg_relative_speed=1-avg if avg >= 0 else -1)
        path = record["geometry"]["points"]
        traffic_segments.append(dict(segment_id=record["id"], road_name=name, item_class=prefab,
                                     width=width, node_a=path[0], node_b=path[-1], curve_points=path[1:-1],
                                     lanes=lanes, seg_stats=stats))

    a, x, b = (-1200, 0), (0, 0), (1200, 0)
    n, p, q = (0, 1500), (1200, 1500), (1200, 600)
    west, east = (-1600, 0), (1850, 0)
    road("西门路", west, a, stage=0)
    road("东门路", b, east, stage=0)
    for left, right in pairwise([a, x, (400, 0), (800, 0), b]):
        road("双湾老街", left, right, jam=(.8, .1), mode="ELEVATED" if left[0] == 400 else "GROUND")
    # 北路跨过学院路，不在交叉点设节点。三条通道的桥跨均覆盖整段河面。
    road("北湾高速", a, (-1200, 300), (-400, 300, 28), (800, 300, 28), (1200, 300), b,
         level="HIGHWAY", speed=100, jam=(.15, .15), stage=0, mode="ELEVATED")
    road("南湾大道", a, (-1200, -150), (400, -150), level="MAIN", speed=80, jam=(0, 0), stage=0)
    road("南湾大道", (400, -150), (800, -150), level="MAIN", speed=80, jam=(0, 0), stage=0, mode="ELEVATED")
    road("南湾大道", (800, -150), (1200, -150), b, level="MAIN", speed=80, jam=(0, 0), stage=0)
    road("学院路", x, n, stage=20)
    road("校门街", n, (-650, 1500), jam=(-1, -1), stage=20)
    road("东湖路", n, p, mode="ELEVATED", stage=20)
    road("会展路", p, q, stage=20)
    road("单行巷", x, (0, -100), jam=(.2,))
    rail = [(-4000, -1800), (-2800, -1800), (-1600, -1800)]
    road("西郊路", west, (-2100, -360), (-2420, -750), (-2650, -1230), (-2800, -1730), stage=30)
    road("站前路", (-4000, -1730), (-2800, -1730), stage=30)
    road("站前路", (-2800, -1730), (-1600, -1730), stage=30)
    road("临港路", east, (1900, -640), (2100, -1200), (2160, -1520), (2160, -2550), stage=40)
    road("仓前路", (2160, -2550), (3440, -2550), stage=40)
    road("码头路", (2160, -2550), (2016, -2550), (2016, -2450), stage=40)

    # 片段边界直接复用原节点。只接入各自一岸，三条跨河路线不受影响。
    ends = {}
    for item in part_nodes:
        if item["id"] in {10038, 10039, 10042, 10153}:
            pos = item["pos"]
            point = (pos["x"], pos["z"], pos["y"])
            node_ids["ROAD", point] = item["id"]
            ends[item["id"]] = point
    fork, ramp = (-2620, 1460), (-3710, 2430)
    road("西岭路", west, (-1750, 550), (-2100, 980), fork, level="MAIN")
    road("西岭里", fork, ends[10153])
    road("岭北大道", fork, (-2890, 1830), (-3460, 2100), ramp, level="MAIN")
    road("西岭出口", ends[10038], (-3780, 2600), ramp, jam=(.12,))
    road("西岭入口", ramp, (-3750, 2640), ends[10039], jam=(.22,))
    road("湖滨路", east, (2140, 550), (2480, 780), (2650, 1200), level="MAIN")
    road("湖滨隧道", (2650, 1200), (2820, 1650, 7), (3030, 2200, 7), (3250, 2650),
         level="MAIN", mode="TUNNEL")
    road("湖滨路", (3250, 2650), ends[10042], level="MAIN")
    road("老城西路", west, (-1310, -540), (-1060, -670), (-840, -670))
    for z in (-326, -498, -670):
        road("里弄横街", (-840, z), (-135, z))
        if z != -670:
            for lane in (-840, -135):
                road("里弄直街", (lane, z), (lane, z-172))

    light = dict(node_id=node("ROAD", x), position=_xyz(x), active=True, custom=False, states=[])
    lanes = [lane for s in traffic_segments for lane in s["lanes"]]
    traffic = dict(schema_version="1.2", city_name="双湾市", timestamp="2026-12-15T00:00:00Z",
                   simulation_paused=True, segments=traffic_segments, lights=[light],
                   stats=dict(source="cs2-native", segments=len(traffic_segments),
                              valid_segments=sum(s["seg_stats"]["weighted_avg_congestion"] >= 0 for s in traffic_segments),
                              lanes=len(lanes), valid_lanes=sum(lane["data_quality"] == 0 for lane in lanes), lights=1))

    def stop(name, point, kind, station=None):
        ident = 3001 + len(stops)
        stops.append(dict(id=ident, network_node_id=None, kind=kind, name=dict(text=name, source="custom"),
                          position=_xyz(point), platform_hint="", source_raw=kind.title() + " Stop",
                          name_kind="station" if station else "stop", name_entity_id=station or ident,
                          station_group=dict(entity_id=station, source="AccessRestriction") if station else None,
                          serving_line_ids=[], serving_group_ids=[]))
        return ident, point

    def line(ident, name, kind, color, visits, bends=None):
        lines.append(dict(id=ident, name=name, kind=kind, user_color=[*color, 255],
                          bidirectional=None, branch="", source_raw=kind.title()))
        # 末次返回首站由最后一个区间表达，不重复添加一条零长度区间。
        legs, path = [], []
        for i, (stop_id, start) in enumerate(visits):
            serving = stops[stop_id-3001]["serving_line_ids"]
            if ident not in serving:
                serving.append(ident)
            j = (i+1) % len(visits)
            end = visits[j][1]
            points = [start, *(bends or {}).get((start, end), ()), end]
            if kind in ("METRO", "TRAIN") and (ident == 4002 or i < 2):
                track = "METRO" if kind == "METRO" else "RAIL"
                mode = "GROUND" if track == "RAIL" else "TUNNEL" if ident == 4001 else "ELEVATED"
                segment(track, points, "Double Train Track" if track == "RAIL" else "Double Subway Track",
                        11, mode, 30)
            part = segment("STOP_LINE", points, "", 0, "GROUND", None)
            part.update(transit_for=kind, lane_summary=None, source_raw="route_path")
            path.append(part["id"])
            legs.append(dict(from_stop_index=i, to_stop_index=j, path_segment_ids=[part["id"]]))
        routes.append(dict(id=ident, line_id=ident, direction="loop", stop_ids=[s for s, _ in visits],
                           is_closed=True, geometry_kind="path_chain", path_segment_ids=path, legs=legs,
                           source_raw=kind.title() + " Line", group_id=None))

    ma, mx, mb = [stop(label, point, "METRO", station)
                  for label, point, station in [("西门站", a, 9002), ("中央站", x, 9001), ("东门站", b, 9003)]]
    m2 = [stop(label, point, "METRO", station) for label, point, station in [
        ("中央站", (0, 12), 9001), ("北站", n, 9004), ("东湖站", p, 9005), ("会展站", q, 9006)]]
    line(4001, "M1 东西线", "METRO", (220, 60, 69), [ma, mx, mb, mx])
    line(4002, "M2 环线", "METRO", (29, 131, 193), m2)
    bus_a = stop("西门公交站", (-1310, 0), "BUS")
    bus_x = stop("中央公交站", (0, 65), "BUS")
    bus_n = stop("北站公交站", n, "BUS")
    turns = {(bus_a[1], bus_x[1]): [x], (bus_x[1], bus_a[1]): [x]}
    line(4003, "公交 1", "BUS", (0, 147, 104), [bus_a, bus_x, bus_n, bus_x], turns)
    line(4004, "公交 2", "BUS", (241, 146, 28), [bus_a, bus_x], turns)
    ta, tx, tb = [stop(label, point, "TRAIN", 9007+i)
                  for i, (label, point) in enumerate(zip(("西郊站", "南站", "南港站"), rail))]
    line(4005, "T1 市郊铁路", "TRAIN", (133, 74, 179), [ta, tx, tb, tx])
    port = stop("双湾码头", (2016, -2408), "FERRY", 9010)
    island = stop("离岛站", (784, -3108), "FERRY")
    line(4006, "F1 渡轮", "FERRY", (13, 161, 192), [port, island])
    return dict(nodes=nodes, networks=networks, traffic=traffic, stops=stops, transit_lines=lines,
                routes=routes, buildings=[_central_station()])
