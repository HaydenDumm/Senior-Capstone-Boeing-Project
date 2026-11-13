"""Readable styling for the five airfield layers (edits the .qgs XML in place of a GUI session)."""
import copy, uuid, sys
from lxml import etree

src, dst = sys.argv[1], sys.argv[2]
tree = etree.parse(src, etree.XMLParser(remove_blank_text=False, huge_tree=True))
r = tree.getroot()


def rgb(c, a=255):
    v = [int(x) for x in c.split(",")]
    return f"{v[0]},{v[1]},{v[2]},{a},rgb:{v[0]/255:.7f},{v[1]/255:.7f},{v[2]/255:.7f},{a/255:.7f}"


def set_opt(sym, **kw):
    for o in sym.iter("Option"):
        if o.get("name") in kw:
            o.set("value", str(kw[o.get("name")]))


def categorized(ml, attr, cats, tweak):
    """Replace the layer renderer with a categorized one built from its first symbol. cats: [(value, label, rgb)]."""
    old = ml.find("renderer-v2")
    base = old.find("symbols")[0]
    new = etree.Element("renderer-v2", {"type": "categorizedSymbol", "attr": attr, "forceraster": "0",
                                         "referencescale": "-1", "symbollevels": "0", "enableorderby": "0"})
    ce = etree.SubElement(new, "categories"); se = etree.SubElement(new, "symbols")
    for i, (val, label, col) in enumerate(cats):
        etree.SubElement(ce, "category", {"symbol": str(i), "uuid": "{%s}" % uuid.uuid4(), "type": "string",
                                          "label": label, "render": "true", "value": val})
        s = copy.deepcopy(base); s.set("name", str(i)); s.set("alpha", "1")
        set_opt(s, color=rgb(col))
        tweak(s, val)
        for l in s.iter("layer"):
            if l.get("class"):
                l.set("id", "{%s}" % uuid.uuid4())
        se.append(s)
    for t in ("rotation", "sizescale", "data-defined-properties"):
        x = old.find(t)
        if x is not None:
            new.append(copy.deepcopy(x))
    new.tail = old.tail
    ml.replace(old, new)


SURF = [("RUNWAY", "Runway", "45,45,48"), ("STOPWAY", "Stopway / overrun", "110,100,70"),
        ("TAXIWAY", "Taxiway", "60,105,175"), ("APRON", "Apron / ramp", "150,175,200"),
        ("RUNWAY_SHOULDER", "Runway shoulder", "190,170,130"), ("TAXIWAY_SHOULDER", "Taxiway shoulder", "165,165,165")]
# mark_type -> (colour, width mm, dashed): centrelines/holds stand out, edges recede
LINES = {"RWY_CENTERLINE": ("255,255,255", 0.3, True), "RWY_EDGE": ("235,235,235", 0.25, False),
         "RWY_END": ("0,200,60", 0.5, False), "RWY_THRESHOLD": ("0,200,60", 0.5, True),
         "TWY_CENTERLINE": ("255,210,0", 0.3, False), "TAXILANE_CENTERLINE": ("230,190,0", 0.25, False),
         "HOLD_RUNWAY": ("230,30,30", 0.7, False), "HOLD_ILS": ("230,0,230", 0.7, False),
         "HOLD_LAHSO": ("255,130,0", 0.7, False), "HOLD_INTERMEDIATE": ("255,170,0", 0.5, True),
         "NON_MOVEMENT_BOUNDARY": ("0,220,255", 0.4, True), "TWY_EDGE": ("235,195,0", 0.2, False),
         "TWY_EDGE_DASHED": ("235,195,0", 0.2, True)}
PTS = [("ARP", "Airport reference point", "255,255,255"), ("RUNWAY_END", "Runway end", "230,40,40"),
       ("THRESHOLD", "Threshold", "40,200,90"), ("DESIGNATION", "Runway number", "255,214,0"),
       ("NAVAID", "Navaid", "190,120,255"), ("SIGN", "Sign", "255,80,80")]

for ml in r.iter("maplayer"):
    lid = ml.findtext("id") or ""
    kind = lid.split("_", 1)[-1].rsplit("_", 5)[0] if "_" in lid else ""
    if kind == "Surfaces":
        def t(s, v):
            set_opt(s, outline_style="no", style="solid")
        categorized(ml, "surface_class", SURF, t)
        lo = ml.find("layerOpacity")
        if lo is not None:
            lo.text = "0.9"
    elif kind == "Points":
        def t(s, v):
            set_opt(s, size="3" if v == "ARP" else "2.2", outline_style="solid", outline_width="0.2",
                    outline_color=rgb("20,20,20"))
        categorized(ml, "point_type", PTS, t)
        # one label per runway end instead of three (end, threshold, designation)
        for ts in ml.iter("text-style"):
            ts.set("fieldName", "CASE WHEN \"point_type\" = 'RUNWAY_END' THEN \"end_id\" END")
            ts.set("isExpression", "1")
    elif kind == "Lights":
        for s in ml.find("renderer-v2").find("symbols"):
            set_opt(s, size="0.55", outline_style="no")
    elif kind == "Marking_Lines":
        rd = ml.find("renderer-v2")
        sym = {s.get("name"): s for s in rd.find("symbols")}
        for c in rd.find("categories"):
            v = c.get("value")
            if v in LINES:
                col, w, dash = LINES[v]
                set_opt(sym[c.get("symbol")], line_color=rgb(col), line_width=w, line_style="dash" if dash else "solid")
    elif kind == "Marking_Areas":
        for s in ml.find("renderer-v2").find("symbols"):
            set_opt(s, color=rgb("245,245,245"), outline_style="no")
open(dst, "wb").write(b'<!DOCTYPE qgis PUBLIC "http://mrcc.com/qgis.dtd" "SYSTEM">\n' + etree.tostring(r, encoding="utf-8"))
print("ok")
