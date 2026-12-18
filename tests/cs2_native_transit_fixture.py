from csmodernmap.cmm import MapDocument


def native_document(sequences=((101, 102, 103, 102, 101),), *, mode="METRO", positions=None):
    positions = positions or {101: (0, 0), 102: (1000, 0), 103: (2000, 0),
                              104: (0, 6), 105: (1000, 6), 106: (2000, 6)}
    stops, routes, networks = [], [], []
    used = sorted({ident for seq in sequences for ident in seq})
    for ident in used:
        x, z = positions[ident]
        stops.append({"id": ident, "network_node_id": 1, "kind": mode,
                      "position": [x, 0, z], "name": {"text": str(ident), "source": "custom"}})
    for index, sequence in enumerate(sequences):
        legs = []
        for stop_index, (a, b) in enumerate(zip(sequence, sequence[1:])):
            ident = -(len(networks) + 1)
            x1, z1 = positions[a]
            x2, z2 = positions[b]
            networks.append({"id": ident, "kind": "STOP_LINE", "transit_for": mode,
                             "start_id": 1, "end_id": 1,
                             "geometry": {"points": [[x1, 0, z1], [x2, 0, z2]]}})
            legs.append({"from_stop_index": stop_index, "to_stop_index": stop_index + 1,
                         "path_segment_ids": [ident]})
        routes.append({"id": 20 + index, "line_id": 10, "stop_ids": sequence,
                       "is_closed": sequence[0] == sequence[-1],
                       "geometry_kind": "path_chain", "legs": legs,
                       "path_segment_ids": [ident for leg in legs for ident in leg["path_segment_ids"]]})
    return MapDocument.from_dict({"schema_version": "cmm-v1",
        "metadata": {"origin": {"game": "cs2"}}, "nodes": [{"id": 1, "pos": [9000, 0, 9000]}],
        "stops": stops, "transit_lines": [{"id": 10, "name": "Test", "kind": mode}],
        "routes": routes, "networks": networks})
