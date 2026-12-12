"""Generate a deterministic flat grid using CMM's existing test records."""
import json, sys
import numpy as np
from pathlib import Path
from zipfile import ZipFile

data = json.loads(Path("tests/fixtures/tiny-city.cmm").read_bytes())
data["schema_version"] = "cmm1.2"
n = int(sys.argv[1])
data["metadata"]["origin"].update(game="cs1",source_name=f"Grid{n}")
grid = dict(rows=256,cols=256,cell=67.5,origin=[-8640,-8640])
z,x=np.indices((256,256))
data["terrain"]=dict(grid,height=dict(grid,data=(10+x//12+z//16).tolist()),
                     water_depth=dict(grid,data=((x>220)*3).tolist()))
road, building = data["networks"][0], data["buildings"][0]
stop, line, route = (data[k][0] for k in ("stops", "transit_lines", "routes"))
for key in ("nodes", "networks", "buildings", "stops", "transit_lines", "routes"):
    data[key] = []
for j in range(n):
    ids = []
    for i in range(n):
        k = 1 + j*n + i
        x, z = (i-n//2)*140, (j-n//2)*140
        p = [x, 0, z]
        data["nodes"].append(dict(id=k, pos=p))
        for delta, name in ((1 if i else 0, f"Row {j}"), (n if j else 0, f"Col {i}")):
            if delta:
                data["networks"].append(dict(road, id=len(data["networks"])+1, start_id=k-delta,
                    end_id=k, geometry=[data["nodes"][k-delta-1]["pos"], p], display_name=name))
        if i and j:
            for offset in (16, 52):
                rect = [[x-offset-u, 0, z-v] for u,v in ((0,16),(28,16),(28,80),(0,80))]
                data["buildings"].append(dict(building, id=len(data["buildings"])+1, footprint=rect))
        if j%2 == 0 and i%5 == 0:
            ids.append(k)
            data["stops"].append(dict(stop,id=k,network_node_id=k,position=p,serving_line_ids=[j+1]))
    if ids:
        data["transit_lines"].append(dict(line,id=j+1,name=f"Bus {j+1}"))
        data["routes"].append(dict(route,id=j+1,line_id=j+1,stop_ids=ids))
with ZipFile(f"Grid{n}.cmm", "w") as out:
    out.writestr("city.json", json.dumps(data, ensure_ascii=False, separators=(",",":")))
print({k: len(v) for k,v in data.items() if isinstance(v,list)})
