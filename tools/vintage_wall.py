#!/usr/bin/env python3
"""Cut the vintage map sheets so that together they make Bulgaria.

    /path/to/envs/geo/bin/python tools/vintage_wall.py ~/.t3/projects/bulgaria-vintage-map

Needs Pillow, NumPy, GeoPandas and Shapely 2.1+. Run it again only when a sheet
is redrawn. It writes assets/img/vintage/*.webp and templates/vintage-wall.html;
build.py then puts the template on the pages. Do not edit the template by hand.

Every sheet is equirectangular, so longitude and latitude run straight across it
and a sheet of any scale lands exactly on its ground by stretching its box.
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from PIL import Image
from shapely import box
from shapely.affinity import affine_transform
from shapely.ops import unary_union

SITE, MAPS = Path(__file__).resolve().parent.parent, Path(sys.argv[1]).expanduser()
sys.path.insert(0, str(MAPS)); sys.dont_write_bytecode = True        # leave no trace in the map project
BORDER = "/Users/bbaid/Documents/GIS/JICA_Geodatabase.gdb"     # the border the sheets themselves are drawn with
Image.MAX_IMAGE_PIXELS = None

# The wall: the ground it covers, and its size in drawing units.
W, S, E, N = 22.03, 41.06, 28.93, 44.40
WIDTH, HEIGHT = 1000, 658
MARGIN, FOOT, BOX = 14, 5, (62, 31)      # paper around the map, credit line and title box, in mm (3_map.py, common.py)
GAP = .013                               # bare wall between two pieces, in degrees

# Where each sheet speaks for the country: the ground nearest to these points is cut from it.
SEEDS = {
    "dunavska_ravnina_zapad": [(22.9, 43.9), (23.6, 43.62), (24.15, 43.55)],
    "dunavska_ravnina_sreda": [(24.9, 43.45), (25.5, 43.4)],
    "dunavska_ravnina_iztok": [(26.4, 43.5), (26.9, 43.75), (26.9, 43.35)],
    "severno_chernomorie": [(28.0, 43.6), (27.8, 43.3), (27.8, 43.0)],
    "stara_planina_zapad": [(22.7, 43.45), (23.1, 43.15), (23.6, 43.05), (23.95, 42.95)],
    "stara_planina_sreda": [(24.6, 42.95), (25.3, 42.95), (25.9, 42.95)],
    "stara_planina_iztok": [(26.5, 42.8), (27.1, 42.85)],
    "kraishte": [(22.8, 42.5), (22.75, 42.2), (22.9, 42.75)],
    "sofia_sredna_gora": [(23.4, 42.65), (23.8, 42.55), (24.15, 42.5)],
    "rozova_dolina": [(24.7, 42.62), (25.2, 42.62), (25.7, 42.62)],
    "trakijska_nizina": [(24.6, 42.2), (25.3, 42.22), (26.0, 42.25)],
    "yuzhno_chernomorie": [(27.45, 42.45), (27.5, 42.15)],
    "rila": [(23.35, 42.13), (23.7, 42.1)],
    "pirin": [(23.35, 41.6), (23.5, 41.75)],
    "rodopi": [(24.2, 41.7), (24.9, 41.6), (25.5, 41.6), (26.0, 41.75)],
}
# The same sheets hung side by side: a row holds columns, a column holds rows, and so on down.
HANG = [
    [["dunavska_ravnina_zapad", "dunavska_ravnina_sreda", "dunavska_ravnina_iztok"],
     ["stara_planina_zapad", "stara_planina_sreda", "stara_planina_iztok"],
     ["kraishte", ["sofia_sredna_gora", "rozova_dolina"], "trakijska_nizina"],
     ["pirin", "rila", "rodopi"]],
    ["severno_chernomorie", "yuzhno_chernomorie"],
]


class Sheet:
    def __init__(self, name):
        cfg = import_module(f"maps.{name}")
        self.name, self.scale, self.bbox = name, cfg.SCALE, cfg.BBOX
        image = Image.open(MAPS / f"{name}.png")
        w, s, e, n = cfg.BBOX
        px = image.info["dpi"][0] / 25.4
        mm_w, mm_h = image.width / px, image.height / px
        lon, lat = (e - w) / (mm_w - 2 * MARGIN), (n - s) / (mm_h - 2 * MARGIN - FOOT)      # degrees in one mm
        self.aspect = mm_w / mm_h
        self.paper = (w - MARGIN * lon, s - (MARGIN + FOOT) * lat, e + MARGIN * lon, n + MARGIN * lat)
        # Cut only from the drawn map, clear of its frame and its title box.
        v, u = getattr(cfg, "CORNER", "bl")
        x = w if u == "l" else e - BOX[0] * lon
        y = s if v == "b" else n - BOX[1] * lat
        title = box(x, y, x + BOX[0] * lon, y + BOX[1] * lat)
        self.drawn = box(w, s, e, n).difference(title)
        self.usable = self.drawn.buffer(-.035)                                 # room for the seams to be straightened
        self.image = image


def pieces(sheets, country):
    """Share the country out: each cell goes to the sheet with the nearest seed among those that show it."""
    step, k = .01, np.cos(np.radians(42.7))
    xs, ys = np.arange(W, E, step), np.arange(S, N, step)
    X, Y = np.meshgrid(xs + step / 2, ys + step / 2)
    cost = []
    for s in sheets:
        d = np.min([np.hypot((X - a) * k, Y - b) for a, b in SEEDS[s.name]], axis=0)
        cost.append(np.where(shapely.contains_xy(s.usable, X, Y), d, np.inf))
    owner = np.where(np.isinf(np.min(cost, axis=0)), len(sheets), np.argmin(cost, axis=0))     # the last number: no sheet
    live = shapely.intersects(country, shapely.box(X - step / 2, Y - step / 2, X + step / 2, Y + step / 2))
    row, col = np.indices(X.shape)
    cells = shapely.box(col, row, col + 1, row + 1)                             # whole numbers, so neighbours share exact edges
    shares = [unary_union(cells[live & (owner == i)]) for i in range(len(sheets) + 1)]
    shares = shapely.coverage_simplify(np.array(shares), .03 / step, simplify_boundary=False)
    shares = [affine_transform(g, (step, 0, 0, step, W, S)) for g in shares]
    parts = [shapely.get_parts(g.intersection(country).buffer(-GAP / 2, join_style="mitre")) for g in shares]
    *cuts, bare = [sorted(p, key=lambda g: -g.area) for p in parts]
    return [c[0] for c in cuts], [g for g in bare if g.area > .02]               # a sheet's stray crumbs are dropped


def morph(piece, paper):
    """The cut outline and the whole sheet as polygons with the same number of corners, so CSS can go from one to the other."""
    w, s, e, n = paper
    ring = np.array(piece.exterior.coords)[:-1]
    if shapely.is_ccw(piece.exterior): ring = ring[::-1]                        # clockwise on the page
    cut = np.c_[(ring[:, 0] - w) / (e - w), (n - ring[:, 1]) / (n - s)] * 100
    lo, hi = cut.min(0), cut.max(0)
    cut = np.roll(cut, -int(np.argmin((((cut - lo) / (hi - lo)) ** 2).sum(1))), axis=0)     # start top left
    legs = np.hypot(*(np.roll(cut, -1, 0) - cut).T)
    at = np.r_[0, np.cumsum(legs)[:-1]] / legs.sum() * 4                        # 0..4, one side of the sheet per unit
    for corner in (1, 2, 3): at[np.argmin(abs(at - corner))] = corner
    assert len(set(at)) == len(at) and {0, 1, 2, 3} <= set(at)
    whole = np.array([[(t % 1, 0), (1, t % 1), (1 - t % 1, 1), (0, 1 - t % 1)][int(t)] for t in at]) * 100
    css = lambda pts: "polygon(" + ",".join(f"{x:.4g}% {y:.4g}%" for x, y in pts) + ")"
    return css(cut), css(whole)


def hang(node, x, y, w, aspects, row=True):
    """Place a row (equal heights) or a column (equal widths) of sheets; yields name, x, y, width."""
    if isinstance(node, str):
        yield node, x, y, w
        return
    ratio = lambda n, r: aspects[n] if isinstance(n, str) else (sum if r else lambda v: 1 / sum(1 / a for a in v))([ratio(c, not r) for c in n])
    h = w / ratio(node, row)
    for child in node:
        r = ratio(child, not row)
        cw = h * r if row else w
        yield from hang(child, x, y, cw, aspects, not row)
        x, y = (x + cw, y) if row else (x, y + w / r)


def export(sheet, out):
    """Write the two web images, unless they are already newer than the sheet."""
    source = MAPS / f"{sheet.name}.png"
    for suffix, side, quality in (("-sm", 1000, 74), ("", 2600, 72)):
        target = out / f"{sheet.name}{suffix}.webp"
        if target.exists() and target.stat().st_mtime > source.stat().st_mtime: continue
        im = sheet.image.convert("RGB"); im.thumbnail((side, side), Image.LANCZOS)
        im.save(target, quality=quality, method=6)


def main():
    sheets = [Sheet(name) for name in SEEDS]
    border = gpd.read_file(BORDER, layer="A_BgBorder_Poly").to_crs(4326).geometry.union_all()
    country = max(shapely.get_parts(border), key=lambda p: p.area).simplify(.012)
    cuts, missing = pieces(sheets, country)
    for s, cut in zip(sheets, cuts):
        assert s.drawn.contains(cut), f"{s.name} is cut outside its map"
    print(f"covered: {sum(c.area for c in cuts) / country.area:.1%}, on no sheet: " + ", ".join(f"{m.area / country.area:.1%} at {m.centroid.x:.2f} E {m.centroid.y:.2f} N" for m in missing))

    px = lambda lon, lat: ((lon - W) / (E - W) * WIDTH, (N - lat) / (N - S) * HEIGHT)
    path = lambda g: "M" + "L".join("{:.1f} {:.1f}".format(*px(*p)) for p in g.exterior.coords[:-1]) + "Z"

    aspects = {s.name: s.aspect for s in sheets}
    spots = list(hang(HANG, 0, 0, 1, aspects))
    tall = max(y + w / aspects[n] for n, x, y, w in spots)
    k = min(WIDTH, HEIGHT / tall)                                               # fit the hang to the wall
    dx, dy = (WIDTH - k) / 2, (HEIGHT - k * tall) / 2
    spots = {n: (dx + x * k, dy + y * k, w * k) for n, x, y, w in spots}

    out = SITE / "assets/img/vintage"
    with ThreadPoolExecutor(4) as pool: list(pool.map(lambda s: export(s, out), sheets))
    rows = []
    for i, (s, cut) in enumerate(zip(sheets, cuts)):
        small = Image.open(out / f"{s.name}-sm.webp")
        x0, y0 = px(s.paper[0], s.paper[3]); x1, y1 = px(s.paper[2], s.paper[1])
        w, h = x1 - x0, y1 - y0
        hx, hy, hw = spots[s.name]
        pad = hw * .015                                                         # air between hung sheets
        zoom_x, zoom_y = (hw - 2 * pad) / w, (hw - 2 * pad) / s.aspect / h
        tilt = (-.5, .35, -.2, .55, -.4)[i % 5]
        css_cut, css_whole = morph(cut, s.paper)
        c = cut.representative_point(); cx, cy = px(c.x, c.y)
        name = "{{" + s.name + "}}"
        scale = f"1:{s.scale:,}".replace(",", "&nbsp;")
        rows.append(f'''  <li style="--i:{i};left:{x0 / WIDTH:.3%};top:{y0 / HEIGHT:.3%};width:{w / WIDTH:.3%};height:{h / HEIGHT:.3%};--hang:translate({(hx + pad - x0) / w:.2%},{(hy + pad - y0) / h:.2%}) scale({zoom_x:.4f},{zoom_y:.4f}) rotate({tilt}deg);--cx:{(cx - x0) / w:.1%};--cy:{(cy - y0) / h:.1%};--cut:{css_cut};--whole:{css_whole}">
    <button type="button" data-lightbox data-group="vintage" data-full="{{{{root}}}}assets/img/vintage/{s.name}.webp" data-caption="{name}, {scale}"><img src="{{{{root}}}}assets/img/vintage/{s.name}-sm.webp" width="{small.width}" height="{small.height}" loading="lazy" alt="{name}, {scale}"></button>
    <span aria-hidden="true">{name}</span>
  </li>''')

    lines = "".join(f'<path d="M{px(d, 0)[0]:.1f} 0V{HEIGHT}"/>' for d in range(23, 29)) + "".join(f'<path d="M0 {px(0, d)[1]:.1f}H{WIDTH}"/>' for d in (42, 43, 44))
    degrees = "".join(f'<text x="{px(d, 0)[0] + 5:.1f}" y="{HEIGHT - 8}">{d}°</text>' for d in range(23, 29)) + "".join(f'<text x="6" y="{px(0, d)[1] - 5:.1f}">{d}°</text>' for d in (42, 43, 44))
    bare = ""
    for m in missing:
        x, y = px(m.representative_point().x, m.representative_point().y)
        bare += f'<path class="chalk-missing" d="{path(m)}"/>'
        if m.area > .2: bare += f'<text class="chalk-ask" x="{x:.0f}" y="{y + 9:.0f}">?</text>'      # no room in a narrow strip
    (SITE / "templates/vintage-wall.html").write_text(f'''<!-- Written by tools/vintage_wall.py. Do not edit by hand. -->
<svg class="chalk" viewBox="0 0 {WIDTH} {HEIGHT}" aria-hidden="true">
  <filter id="chalk" x="-5%" y="-5%" width="110%" height="110%"><feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="2" seed="4"/><feDisplacementMap in="SourceGraphic" scale="2.4"/></filter>
  <g filter="url(#chalk)">
    <g class="chalk-grid">{lines}{degrees}</g>
    <path class="chalk-line" d="{path(country.buffer(.045).simplify(.012))}"/>
    {bare}
    <g class="chalk-names">
      <text x="300" y="62">Румъния</text>
      <text x="40" y="300" transform="rotate(-82 40 300)">Сърбия</text>
      <text class="small" x="8" y="545">Северна<tspan x="8" dy="21">Македония</tspan></text>
      <text x="172" y="640">Гърция</text>
      <text x="765" y="560">Турция</text>
      <text x="950" y="440" transform="rotate(-82 950 440)">Черно море</text>
      <path d="M880 300q9-9 18 0t18 0t18 0M905 495q9-9 18 0t18 0t18 0M872 420q9-9 18 0t18 0t18 0"/>
    </g>
  </g>
</svg>
<ul class="sheets">
''' + "\n".join(rows) + "\n</ul>\n", encoding="utf-8")


main()
