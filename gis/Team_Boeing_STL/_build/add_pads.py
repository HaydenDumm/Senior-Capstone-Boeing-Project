"""Blast pads / overruns as STOPWAY: one rectangle per runway end, aligned to the runway axis and sized from the
imagery (a = metres out from the runway end, b = metres across, + to the left of the outward direction). Only the
part not already covered is added, so the pad meets the existing surfaces edge to edge.
usage: add_pads.py SURF.gpkg PAD_SPEC.json OUT.gpkg"""
import os, sys, os, json, warnings
warnings.filterwarnings("ignore")
import geopandas as gpd
from shapely.geometry import Polygon
from shapely.ops import unary_union
sys.path.insert(0, "/home/claude/src")
from surf_common import P, polys, tm_of
src, spec_p, dst = sys.argv[1:4]
# end index (pad_spec order) -> (a0, a1, b0, b1, end name); measured from imagery 2026-11-09
PADS = [(0, 0, 30, -32, 32, "06"), (1, 0, 30, -33, 31, "24"), (2, 0, 127, -32, 33, "11"), (3, 0, 121, -32, 33, "29"),
        (4, 0, 60, -23, 23, "30R"), (5, 0, 80, -33, 33, "12L")]
OVERRIDE = {"11", "29"}
hard_tw = gpd.read_file("/home/claude/cons/clean/nf/polished.gpkg")
if os.environ.get("PADS"):   # other fields: [[end index, a0, a1, b0, b1, name], ...] from a json file
    PADS = [tuple(x) for x in json.load(open(os.environ["PADS"]))]; OVERRIDE = set(json.load(open(os.environ["PADS"] + ".override"))) if os.path.exists(os.environ["PADS"] + ".override") else set()
s = gpd.read_file(src); tm = tm_of(s[s.surface_class == "RUNWAY"]); s = s.to_crs(tm).reset_index(drop=True)
ends = json.load(open(spec_p))["ends"]
hard_tw = hard_tw[hard_tw.surface_class == "TAXIWAY"].to_crs(tm).geometry.union_all()
U = P(s.geometry.union_all())
rows, tot = [], 0.0
for i, a0, a1, b0, b1, name in PADS:
    e = ends[i]; ux, uy = e["ux"], e["uy"]; nx, ny = -uy, ux
    pt = lambda a, b: (e["x"] + ux * a + nx * b, e["y"] + uy * a + ny * b)
    rect = Polygon([pt(a0 - 1, b0), pt(a1, b0), pt(a1, b1), pt(a0 - 1, b1)])   # 1 m back so it seals against the runway end
    if name in OVERRIDE:   # the pad rectangle is the surface there: earlier taxiway/shoulder pieces inside it give way
        RW = P(s[s.surface_class == "RUNWAY"].geometry.union_all())
        add = P(rect.difference(RW))
        # leftovers of earlier pieces just outside the pad's long sides (past the runway-end connectors) are grass
        side = P(unary_union([Polygon([pt(15, b0 - 12), pt(a1 + 12, b0 - 12), pt(a1 + 12, b0), pt(15, b0)]),
                              Polygon([pt(15, b1), pt(a1 + 12, b1), pt(a1 + 12, b1 + 12), pt(15, b1 + 12)]),
                              Polygon([pt(a1, b0 - 12), pt(a1 + 12, b0 - 12), pt(a1 + 12, b1 + 12), pt(a1, b1 + 12)])]))
        s["geometry"] = [g if c in ("RUNWAY", "TAXIWAY") else P(P(g).difference(side)) for g, c in zip(s.geometry, s.surface_class)]
        s["geometry"] = [g if c != "TAXIWAY" else P(P(g).difference(side.difference(P(hard_tw).buffer(0.1)))) for g, c in zip(s.geometry, s.surface_class)]
        s["geometry"] = [g if c == "RUNWAY" else P(P(g).difference(add)) for g, c in zip(s.geometry, s.surface_class)]
        U = P(s.geometry.union_all())
    else:
        add = P(rect.difference(U))
    add = P(add.buffer(-0.4, join_style="mitre").buffer(0.4, join_style="mitre"))   # drop slivers along existing edges
    add = P(unary_union([q for q in polys(add) if q.area >= 5]))
    if add.is_empty:
        continue
    tot += add.area; U = P(U.union(add))
    rows.append(dict(surface_class="STOPWAY", ref=name, surface="", movement_area="N", src="Esri World Imagery",
                     src_date="2026-11-09", method="IMAGERY", verified=0, fidelity="MEDIUM",
                     notes=f"Blast pad / overrun off runway end {name}; rectangle on the runway axis, sized from imagery.",
                     geometry=add))
    print(name, round(add.area), "m2")
pad = gpd.GeoDataFrame(rows, geometry="geometry", crs=tm)
out = gpd.GeoDataFrame(list(s.to_dict("records")) + list(pad.to_dict("records")), geometry="geometry", crs=tm)
rr = []
for _, r in out.iterrows():
    for q in polys(P(r.geometry)):
        if q.area >= 1:
            d = r.to_dict(); d["geometry"] = q; rr.append(d)
out = gpd.GeoDataFrame(rr, geometry="geometry", crs=tm)
if os.path.exists(dst):
    os.remove(dst)
out.to_crs(4326).to_file(dst, layer=os.environ.get("ICAO", "KSTL") + "_Surfaces", driver="GPKG", geometry_type="Polygon")
print(f"pads added {tot:.0f} m2 | features {len(out)}")
