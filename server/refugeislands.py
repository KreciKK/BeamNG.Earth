"""Pedestrian refuge islands (azyle) at crossings.

Sources (most useful first):
  1. Overture land_use class=traffic_island polygons (from OSM area:highway=traffic_island etc.)
  2. Infrastructure nodes tagged crossing:island=yes or traffic_calming=island

Each island gets a cobble/concrete pad drawn as a filled road-mesh polygon on the mark layer
(1 cm over asphalt so it shows through) and a raised curb ring as a sidewalk walk. Node islands
also widen the carriageway locally (tapers), paint a zebra split over the pad, hatched centre
gore, and in Poland get U-5a posts with yellow bases and C-9 keep-right discs on both noses
plus D-6 pedestrian-crossing signs on each approach.
"""
import json
import logging
import math
import os

import numpy as np

import furniture
import dmath
import dnp

# procedural pad when only a node is mapped (no polygon)
CROSSWALK_W = 3.0               # zebra depth along the road (junctions.CROSSWALK["w"] / P-10)
U5A_NOSE_M = 1.0                # clear length past the zebra for each U-5a
U5A_NOSE_MIN_M = 0.7            # floor per nose when the site is cramped
# along = zebra + room for bollards on both noses (never shorter than the crossing)
ISLAND_ALONG_M = CROSSWALK_W + 2.0 * U5A_NOSE_M          # 5.0 m typical
ISLAND_ALONG_MIN_M = CROSSWALK_W + 2.0 * U5A_NOSE_MIN_M  # 4.4 m floor
ISLAND_ACROSS_M = 2.2           # pad half-width when we flare a 2-lane road (+1 lane)
ISLAND_ACROSS_MIDLANE_M = 3.0   # pad width when the carriageway already has a centre lane (~1 lane)
NODE_NEAR_M = 4.0
ONE_ISLAND_M = 4.5            # min centre spacing; tighter pairs shrink along instead of dropping
ON_JUNCTION_M = 1.0
MIN_POLY_AREA_M2 = 1.5          # smaller than a plaza; real refuges are a few m2
CURB_BAND_M = 0.6               # raised curb ring width around a mapped polygon
# local carriageway flare so travel lanes stay usable beside the island (2-lane only)
REFUGE_WIDEN_M = 3.3            # ~ one primary lane (roads.LANE_W["primary"])
REFUGE_SPAN_M = 32.0
MIN_LANE_BESIDE_M = 2.75        # if base width cannot leave this beside the pad, shrink along
# P-21 "powierzchnia wyłączona z ruchu": solid borders + V chevrons pointing at the island
# (only when we flared a 2-lane road; skipped when the island already sits in a centre lane)
HATCH_STEP_M = 2.0
HATCH_BORDER_W = 0.20
HATCH_CHEVRON_W = 0.28
HATCH_TIP_HALF_M = 0.15         # half-width at the far tip (tapers out to island across)
HATCH_LOOK = {"m": "line_white", "tl": 6.4, "p": 15, "layer": "mark"}
D6_ALONG_M = 0.4                # D-6 sits just before the zebra edge on each approach
D6_OFF_CURB_M = 0.9             # sideways past the (widened) carriageway edge
U5A_COUNTRIES = frozenset({"PL"})
D6_COUNTRIES = frozenset({"PL"})
BOLLARD_GROUP = "pl_u5a"        # yellow U-5a base + steel pole + C-9 disc (one Forest item)
C9_GROUP = "pl_c9"              # legacy name; C-9 face is baked into pl_u5a now
D6_GROUP = "pl_d6"
U5A_HEIGHT_M = 2.6              # same overall height as D-6 (plate ~2.1 m)
C9_HEIGHT_M = 1.55
D6_HEIGHT_M = 2.6
U5A_BASE_H_M = 0.36             # yellow plastic base height
C9_PLATE_Z0 = 1.85              # match D-6 plate height
C9_PLATE_Z1 = 2.45
C9_DISC_R = 0.30
CROSSING_CLASSES = ("crossing", "pedestrian_crossing")
YES = ("yes", "1", "true")
# mark layer: 1 cm over asphalt (roadmesh.LIFT); cobble reads as the island surface
PAD = {"m": "italy_cobblestone", "tl": 2.5, "p": 15, "layer": "mark"}


def tagged(tags):
    """True when OpenStreetMap says this node has a pedestrian refuge island."""
    if not tags:
        return False
    if str(tags.get("crossing:island", "")).lower() in YES:
        return True
    return str(tags.get("traffic_calming", "")).lower() == "island"


def land_rings(feats_list):
    """[(outer lon/lat (k, 2), [hole lon/lat rings])] of Overture land_use class=traffic_island."""
    out = []
    if not feats_list:
        return out
    for f in feats_list:
        if f is None or not len(f):
            continue
        cls = f.attrs.get("class")
        if cls is None:
            continue
        hit = np.asarray(cls).astype(str) == "traffic_island"
        for i in np.flatnonzero(hit):
            for part in f.parts(i):
                if len(part) and len(part[0]) >= 4:
                    out.append((np.asarray(part[0], np.float64),
                                [np.asarray(h, np.float64) for h in part[1:]]))
    return out


def read_land(md, frame, keys):
    """land_rings of the map cells keys; [] when none, None when land_use cannot be read."""
    try:
        return land_rings([md.cell(k, layers=("land_use",), kind="demand").layers.get("land_use")
                           for k in keys])
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("refuge land: %s: %s", type(e).__name__, e)
        return None


def nodes(frame, infra_list):
    """[(x, y)] of infrastructure nodes tagged as a refuge island; None when unreadable."""
    if not infra_list or all(f is None for f in infra_list):
        return None
    seen, found = set(), []
    for f in infra_list:
        if f is None or not len(f):
            continue
        cls, sub, tags = f.attrs.get("class"), f.attrs.get("subtype"), f.attrs.get("tags")
        if cls is None:
            continue
        if tags is None:
            return None
        classes = np.asarray(cls).astype(str)
        hit = np.ones(len(classes), bool)
        if sub is not None:
            hit &= np.asarray(sub).astype(str) == "transportation"
        for i in np.flatnonzero(hit):
            fid = str(f.ids[i])
            if fid in seen:
                continue
            try:
                tag = json.loads(str(tags[i]))
            except ValueError:
                tag = {}
            if not isinstance(tag, dict) or not tagged(tag):
                continue
            if str(classes[i]) not in CROSSING_CLASSES and str(tag.get("traffic_calming", "")).lower() != "island":
                continue
            seen.add(fid)
            a = f.coord_off[f.ring_off[f.part_off[i]]]
            b = f.coord_off[f.ring_off[f.part_off[i + 1]]]
            found.append(f.lonlat[a:b].mean(axis=0))
    if not found:
        return []
    ll = np.asarray(found, np.float64)
    e, n, _ = frame.geodetic_to_enu(ll[:, 1], ll[:, 0], 0.0)
    return [(float(x), float(y)) for x, y in zip(np.asarray(e), np.asarray(n))]


def read(md, frame, keys):
    """nodes of the map cells keys; None when infrastructure cannot be read."""
    try:
        return nodes(frame, [md.cell(k, layers=("infrastructure",), kind="demand").layers.get("infrastructure")
                             for k in keys])
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("refuge islands: %s: %s", type(e).__name__, e)
        return None


def _area2(xy):
    x, y = xy[:, 0], xy[:, 1]
    return float(dnp.dot(x, np.roll(y, -1)) - dnp.dot(y, np.roll(x, -1)))


def _pad_chunk(xy):
    """Filled mark-layer polygon chunk for an island pad in frame xy (k, 2), CCW."""
    if len(xy) < 3:
        return None
    poly = np.c_[xy, np.zeros(len(xy))]
    return {**PAD, "w": 0.0, "poly": [[round(float(v), 3) for v in q] for q in poly], "n": []}


def _curb_walk(xy, z=0.0):
    """Closed curb sidewalk walk around ring xy (k, 2); None if too small."""
    if len(xy) < 3:
        return None
    ring = np.c_[xy, np.full(len(xy), z)]
    # ensure CCW so side=+1 (left) faces inward
    if _area2(xy) < 0:
        ring = ring[::-1]
    closed = np.vstack([ring[-1:], ring, ring[:2]])
    import roads as roadsmod
    band = roadsmod.offset_polyline(closed, CURB_BAND_M / 2)[1:-1]
    if len(band) < 2:
        return None
    return {"pts": band, "side": 1, "caps": (False, False), "ramps": [],
            "w": CURB_BAND_M, "fid": "refuge"}


def _line_seg_index(roads):
    """Shared segment index for snap/place/tapers: (lines, a, b, own, d, l2, meet)."""
    lines = [(fid, spec, np.asarray(pts, np.float64)) for fid, spec, pts, _ in roads
             if spec.kind in ("paved", "cobble") and spec.cls != "motorway" and len(pts) >= 2]
    if not lines:
        return None
    a = np.vstack([pts[:-1, :3] for _, _, pts in lines])
    b = np.vstack([pts[1:, :3] for _, _, pts in lines])
    own = np.repeat(np.arange(len(lines)), [len(pts) - 1 for _, _, pts in lines])
    d = b[:, :2] - a[:, :2]
    l2 = np.maximum((d * d).sum(1), 1e-9)
    meet = np.array([arms[0][3][:2] for arms in furniture._arms(roads).values() if len(arms) >= 3]).reshape(-1, 2)
    return lines, a, b, own, d, l2, meet


def _lane_w(spec):
    import roads as roadsmod
    return float(roadsmod.LANE_W.get(spec.cls, REFUGE_WIDEN_M))


def _widen_m(spec):
    """Extra carriageway width for a refuge flare; 0 when the road already has a centre lane."""
    if _has_centre_lane(spec):
        return 0.0
    return _lane_w(spec)


def _has_centre_lane(spec):
    """True when the mapped carriageway already holds ~3 travel lanes (island fills the middle)."""
    lanes = getattr(spec, "lanes", None)
    try:
        if lanes is not None and int(lanes) >= 3:
            return True
    except (TypeError, ValueError):
        pass
    # width already fits three class lanes (e.g. primary 3×3.3 ≈ 9.9 m)
    return float(spec.width) + 0.4 >= 3.0 * _lane_w(spec)


def _across_for(spec):
    """Half-width of the pad across the road."""
    if _has_centre_lane(spec):
        # fill ~one centre lane, leave travel lanes either side
        return min(ISLAND_ACROSS_MIDLANE_M, max(2.0, _lane_w(spec) - 0.2)) / 2.0
    return ISLAND_ACROSS_M / 2.0


def _along_for(spec, c, fid, u, taken, meet):
    """Island length along the road: zebra + 2× U-5a noses; shrink toward MIN when cramped."""
    along = ISLAND_ALONG_M
    half_across = _across_for(spec)
    across = half_across * 2.0
    # travel lanes must fit beside the pad on the base (pre-taper) width
    room = float(spec.width) - across
    if room < 2.0 * MIN_LANE_BESIDE_M and not _has_centre_lane(spec):
        along = ISLAND_ALONG_MIN_M
    if len(meet) and dnp.hypot(*(meet - c).T).min() < ON_JUNCTION_M + along / 2.0:
        along = ISLAND_ALONG_MIN_M
    for f, e, al in taken:
        if f != fid:
            continue
        gap = float(dnp.hypot(*(c - e)))
        need = (along + al) / 2.0 + 0.5
        if gap < need:
            along = min(along, max(ISLAND_ALONG_MIN_M, 2.0 * (gap - al / 2.0 - 0.5)))
    return max(ISLAND_ALONG_MIN_M, min(ISLAND_ALONG_M, along)), half_across


def snap(roads, islands):
    """Snap node islands onto paved roads: [{fid, spec, c, u, n, z, along, across}]."""
    out, taken = [], []
    if not islands:
        return out
    idx = _line_seg_index(roads)
    if idx is None:
        return out
    lines, a, b, own, d, l2, meet = idx
    for x, y in islands:
        t = np.clip(((np.array([x, y]) - a[:, :2]) * d).sum(1) / l2, 0.0, 1.0)
        q = a[:, :2] + d * t[:, None]
        off = dnp.hypot(q[:, 0] - x, q[:, 1] - y)
        i = int(np.argmin(off))
        if off[i] > NODE_NEAR_M:
            continue
        fid, spec, _ = lines[own[i]]
        c = q[i]
        if len(meet) and dnp.hypot(*(meet - c).T).min() < ON_JUNCTION_M:
            continue
        if any(f == fid and dnp.hypot(*(c - e)) < ONE_ISLAND_M for f, e, _ in taken):
            continue
        u = d[i] / float(np.sqrt(l2[i]))
        nrm = np.array([-u[1], u[0]])
        along, across = _along_for(spec, c, fid, u, taken, meet)
        if any(f == fid and dnp.hypot(*(c - e)) < (along + al) / 2.0 + 0.4 for f, e, al in taken):
            along = ISLAND_ALONG_MIN_M
        taken.append((fid, c.copy(), along))
        z = float(a[i, 2] + t[i] * (b[i, 2] - a[i, 2]))
        out.append({"fid": fid, "spec": spec, "c": c, "u": u, "n": nrm, "z": z,
                    "along": along, "across": across,
                    "midlane": _has_centre_lane(spec)})
    return out


def tapers_by_fid(frame, snaps):
    """fid -> ((lon, lat, target_width_m, span_m), ...) for taper_widths / road_tapers merge.

    Skipped when the road already has a centre lane — the island fills that lane.
    """
    by = {}
    if not snaps or frame is None:
        return by
    for s in snaps:
        if s.get("midlane"):
            continue
        widen = _widen_m(s["spec"])
        if widen < 0.5:
            continue
        target = float(s["spec"].width) + widen
        if float(s["spec"].width) + 0.5 >= target:
            continue
        la, lo, _ = frame.enu_to_geodetic([s["c"][0]], [s["c"][1]], [0.0])
        by.setdefault(s["fid"], []).append((float(lo[0]), float(la[0]), target, REFUGE_SPAN_M))
    return {fid: tuple(rows) for fid, rows in by.items()}


def place_polys(frame, elev, rings, box):
    """(walks, chunks, gaps) for land_use traffic_island rings [(outer lon/lat, holes)] in tile box.

    gaps: [(cx, cy, half_across)] for splitting zebra paint over the island.
    """
    walks, chunks, gaps = [], [], []
    if not rings:
        return walks, chunks, gaps
    x0, y0, x1, y1 = box
    for outer, _holes in rings:
        e, n, _ = frame.geodetic_to_enu(outer[:, 1], outer[:, 0], 0.0)
        xy = np.stack([np.asarray(e), np.asarray(n)], 1)
        if dnp.hypot(*(xy[0] - xy[-1])) < 1e-6:
            xy = xy[:-1]
        if len(xy) < 3:
            continue
        if xy[:, 0].max() < x0 or xy[:, 0].min() > x1 or xy[:, 1].max() < y0 or xy[:, 1].min() > y1:
            continue
        a2 = _area2(xy)
        if abs(a2) / 2 < MIN_POLY_AREA_M2:
            continue
        if a2 < 0:
            xy = xy[::-1]
        c = xy.mean(0)
        # one tile owns each island (by centre); refuges are small, so no border split
        if not (x0 <= c[0] < x1 and y0 <= c[1] < y1):
            continue
        la, lo, _ = frame.enu_to_geodetic(xy[:, 0], xy[:, 1], np.zeros(len(xy)))
        z = float(np.mean(np.asarray(elev(la, lo), np.float64)))
        pad = _pad_chunk(xy)
        if pad is not None:
            chunks.append(pad)
        curb = _curb_walk(xy, z)
        if curb is not None:
            walks.append(curb)
        ext = xy.max(0) - xy.min(0)
        gaps.append((float(c[0]), float(c[1]), float(max(0.6, 0.35 * min(ext)))))
    return walks, chunks, gaps


def _corners(c, u, nrm, half_along, half_across):
    return np.array([
        c + u * half_along + nrm * half_across,
        c - u * half_along + nrm * half_across,
        c - u * half_along - nrm * half_across,
        c + u * half_along - nrm * half_across,
    ])


def place_snaps(snaps):
    """(walks, chunks, gaps) for snap() results."""
    walks, chunks, gaps = [], [], []
    for s in snaps:
        half_along, half_across = s["along"] / 2.0, s["across"]
        corners = _corners(s["c"], s["u"], s["n"], half_along, half_across)
        pad = _pad_chunk(corners)
        if pad is not None:
            chunks.append(pad)
        curb = _curb_walk(corners, s["z"])
        if curb is not None:
            walks.append(curb)
        gaps.append((float(s["c"][0]), float(s["c"][1]), half_across))
    return walks, chunks, gaps


def place(roads, islands):
    """(walks, chunks, gaps) for node islands [(x, y)] snapped onto paved roads."""
    return place_snaps(snap(roads, islands))


def hatch_chunks(snaps):
    """P-21 excluded-area paint: tapering borders + V chevrons (2-lane flare only)."""
    import roads as roadsmod
    out = []
    for s in snaps:
        if s.get("midlane"):
            continue  # centre lane already is the island — no painted gore
        c, u, nrm, z = s["c"], s["u"], s["n"], s["z"]
        half_max = float(s["across"])  # full width at the island nose
        nose0 = s["along"] / 2.0 + 0.15
        reach = max(nose0 + 4.0, REFUGE_SPAN_M * 0.45)
        span = reach - nose0

        def half_at(dist):
            # tip far away → full width at the island (expand toward the crossing)
            t = np.clip((dist - nose0) / max(span, 1e-6), 0.0, 1.0)
            return HATCH_TIP_HALF_M + (half_max - HATCH_TIP_HALF_M) * (1.0 - t)

        for sign in (-1.0, 1.0):
            # solid borders: piecewise along the taper
            nseg = max(4, int(span / 2.0))
            for side in (-1.0, 1.0):
                pts = []
                for k in range(nseg + 1):
                    dist = nose0 + span * (k / nseg)
                    h = half_at(dist)
                    p = c + u * (sign * dist) + nrm * (side * h)
                    pts.append(np.r_[p, z])
                out.append(roadsmod._chunk(HATCH_LOOK, HATCH_BORDER_W, np.stack(pts)))
            # V chevrons: apex toward the island; arms span local half-width
            dist = nose0 + HATCH_STEP_M * 0.35
            while dist < reach - 0.3:
                h = half_at(dist)
                if h < 0.35:
                    dist += HATCH_STEP_M
                    continue
                p = c + u * (sign * dist)
                tip = p + u * (-sign * h)
                left = np.r_[p - nrm * h, z]
                right = np.r_[p + nrm * h, z]
                apex = np.r_[tip, z]
                out.append(roadsmod._chunk(HATCH_LOOK, HATCH_CHEVRON_W, np.stack([left, apex])))
                out.append(roadsmod._chunk(HATCH_LOOK, HATCH_CHEVRON_W, np.stack([apex, right])))
                dist += HATCH_STEP_M
    return out


def crosswalks_from_snaps(snaps):
    """Kerb-to-kerb zebra bands at each island (split later by gap_crosswalks over the pad).

    Mid-block OSM crossings are only painted via secrossings for SE; elsewhere a refuge
    island still needs its P-10 zebra. Uses the locally flared carriageway width.
    """
    out = []
    for s in snaps:
        half = (float(s["spec"].width) + _widen_m(s["spec"])) / 2.0
        c, nrm, z = s["c"], s["n"], s["z"]
        out.append({"a": np.r_[c + nrm * half, z], "b": np.r_[c - nrm * half, z],
                    "w": CROSSWALK_W})
    return out


def _yaw_deg(travel_xy):
    """Forest yaw so the face looks toward oncoming traffic along travel_xy."""
    t = np.asarray(travel_xy, np.float64)
    L = float(dnp.hypot(*t))
    if L < 1e-9:
        return 0.0
    t = t / L
    return float(math.degrees(dmath.atan2(-t[0], t[1])))


def _right_of(travel, left_hand=False):
    """Unit sideways to the driver's right for travel direction."""
    t = np.asarray(travel, np.float64)
    L = float(dnp.hypot(*t))
    if L < 1e-9:
        return np.array([1.0, 0.0])
    t = t / L
    # clockwise from travel = right in RHT
    r = np.array([t[1], -t[0]])
    return -r if left_hand else r


def props(snaps, country=None, left_hand=False):
    """Forest rows: PL U-5a+C-9 on both noses, and D-6 on each approach before the zebra."""
    cc = str(country or "").upper()
    if not snaps or (cc not in U5A_COUNTRIES and cc not in D6_COUNTRIES):
        return []
    rows = []
    for s in snaps:
        # bollards sit on the noses, past the zebra band
        half = max(CROSSWALK_W / 2.0 + 0.35, s["along"] / 2.0 - 0.25)
        half = min(half, s["along"] / 2.0 - 0.1)
        half_w = (float(s["spec"].width) + _widen_m(s["spec"])) / 2.0
        z = float(s["z"])
        if cc in U5A_COUNTRIES:
            for sign in (-1.0, 1.0):
                # nose facing traffic coming from -sign * u
                nose = s["c"] + s["u"] * (sign * half)
                travel = -sign * s["u"]
                if left_hand:
                    travel = -travel
                yaw = _yaw_deg(travel)
                # one item: yellow base + steel pole + C-9 at D-6 height
                rows.append([BOLLARD_GROUP, round(float(nose[0]), 2), round(float(nose[1]), 2),
                             round(z, 2), yaw, 1.0, U5A_HEIGHT_M, 0.0])
        if cc in D6_COUNTRIES:
            # one D-6 per approach with traffic (one-way: only the travel sense)
            senses = (1.0,) if s["spec"].oneway else (-1.0, 1.0)
            for sign in senses:
                # travel along +sign * u approaches the crossing from -sign side
                travel = sign * s["u"]
                if left_hand:
                    travel = -travel
                yaw = _yaw_deg(travel)
                along = CROSSWALK_W / 2.0 + D6_ALONG_M
                right = _right_of(travel, left_hand)
                pos = s["c"] - travel * along + right * (half_w + D6_OFF_CURB_M)
                rows.append([D6_GROUP, round(float(pos[0]), 2), round(float(pos[1]), 2),
                             round(z, 2), yaw, 1.0, D6_HEIGHT_M, 0.0])
    return rows


def _write_d6_png(path, size=1024):
    """Rasterize PL D-6 (fallback if the shipped face PNG is missing)."""
    from PIL import Image, ImageDraw
    s = size / 602.0

    def xy(*pts):
        return [(p[0] * s, p[1] * s) for p in pts]

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1 * s, 1 * s, 601 * s, 601 * s], radius=30 * s, fill=(255, 255, 255, 255))
    d.rounded_rectangle([7 * s, 7 * s, 595 * s, 595 * s], radius=24 * s, fill=(0, 51, 153, 255))
    d.polygon(xy((301, 11), (11, 511), (591, 511)), fill=(255, 255, 255, 255))
    d.ellipse([277 * s, 97 * s, 325 * s, 145 * s], fill=(0, 0, 0, 255))
    body = [
        (301.91, 150.19), (263.74, 234.69), (209.37, 289.67), (222.03, 314.08),
        (292.04, 244.79), (301.53, 308.71), (254.93, 374.34), (223.96, 467.04),
        (191.08, 473.49), (191.12, 483.17), (251.29, 494.05), (283.65, 393.84),
        (323.27, 346.70), (396.99, 469.82), (376.05, 486.51), (376.05, 495.97),
        (396.06, 495.97), (433.69, 474.33), (358.75, 319.89), (361.48, 311.05),
        (352.19, 251.11), (351.81, 218.24), (376.41, 247.81), (376.41, 333.82),
        (400.73, 319.82), (400.73, 233.38), (349.26, 166.25), (301.91, 150.19),
    ]
    d.polygon(xy(*body), fill=(0, 0, 0, 255))
    d.polygon(xy((89.2, 409.25), (76.59, 430.97), (225.54, 430.97), (232.72, 409.25)), fill=(0, 0, 0, 255))
    d.polygon(xy((287.84, 409.25), (280.89, 430.97), (360.72, 430.97), (347.84, 409.25)), fill=(0, 0, 0, 255))
    d.polygon(xy((413.22, 409.25), (424.22, 430.97), (525.40, 430.97), (513.36, 409.25)), fill=(0, 0, 0, 255))
    img.save(path, "PNG")
    return path


def _d6_shape_is_textured(path):
    """True when bne_pl_d6.cdae already uses the face texture material (not the old procedural mesh)."""
    try:
        import cdae
        mats = cdae.read(path).get("materials") or []
        return any(str(m.get("name", "")) == "bne_pl_d6" for m in mats)
    except Exception:
        return False


def _ensure_c9_material(root):
    """Register bne_pl_c9 face material (C-5 rotated → C-9 PNG)."""
    import json
    png = os.path.join(root, "bne_pl_c9.png")
    mats_path = os.path.join(root, "main.materials.json")
    if not os.path.isfile(png):
        return False
    tex = "/levels/beamng_earth/art/shapes/beamngEarth/europe_infrastructure/bne_pl_c9.png"
    if os.path.isfile(mats_path):
        with open(mats_path, encoding="utf-8") as fh:
            mats = json.load(fh)
    else:
        mats = {}
    mats["bne_pl_c9"] = {
        "name": "bne_pl_c9", "mapTo": "bne_pl_c9", "class": "Material",
        "Stages": [{
            "colorMap": tex,
            "diffuseColor": [1, 1, 1, 1],
            "specular": [0.45, 0.45, 0.45, 1.0],
            "specularPower": 24,
            "pixelSpecular": True,
        }, {}, {}, {}],
        "alphaTest": True,
        "alphaRef": 120,
        "doubleSided": False,
    }
    with open(mats_path, "w", encoding="utf-8") as fh:
        json.dump(mats, fh, indent=2)
        fh.write("\n")
    return True


def ensure_c9_asset(force=False):
    """Ensure C-9 face PNG material exists (disc is baked into pl_u5a)."""
    root = os.path.join(os.path.dirname(__file__), "..", "mod", "beamng_earth", "levels", "beamng_earth",
                        "art", "shapes", "beamngEarth", "europe_infrastructure")
    root = os.path.normpath(root)
    png = os.path.join(root, "bne_pl_c9.png")
    if not os.path.isfile(png):
        logging.getLogger("earthd.refugeislands").debug("pl_c9 png missing: %s", png)
        return None
    try:
        _ensure_c9_material(root)
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("pl_c9 material: %s: %s", type(e).__name__, e)
        return None
    return png


D6_MESH_VER = "3"  # 3: textured face + steel back (not double-sided PNG)


def ensure_d6_asset(force=False):
    """Ensure pl_d6 face PNG + cdae (steel post + textured front, metal back)."""
    root = os.path.join(os.path.dirname(__file__), "..", "mod", "beamng_earth", "levels", "beamng_earth",
                        "art", "shapes", "beamngEarth", "europe_infrastructure")
    root = os.path.normpath(root)
    path = os.path.join(root, "bne_pl_d6.cdae")
    png = os.path.join(root, "bne_pl_d6.png")
    ver = os.path.join(root, "bne_pl_d6.meshver")
    mats_path = os.path.join(root, "main.materials.json")
    ver_ok = os.path.isfile(ver) and open(ver, encoding="utf-8").read().strip() == D6_MESH_VER
    stale = (not ver_ok or not os.path.isfile(path) or not _d6_shape_is_textured(path))
    if os.path.isfile(path) and os.path.isfile(png) and not force and not stale:
        return path
    try:
        import cdae
        import json
    except Exception:
        return None
    try:
        os.makedirs(root, exist_ok=True)
        # keep a committed face PNG; never overwrite an existing face with the fallback draw
        if not os.path.isfile(png):
            _write_d6_png(png)
        tex = "/levels/beamng_earth/art/shapes/beamngEarth/europe_infrastructure/bne_pl_d6.png"
        if os.path.isfile(mats_path):
            with open(mats_path, encoding="utf-8") as fh:
                mats = json.load(fh)
        else:
            mats = {}
        # v1.0 colorMap (same as km/h sign faces) — PBR 1.5 alone was unreliable on Forest props
        mats["bne_pl_d6"] = {
            "name": "bne_pl_d6", "mapTo": "bne_pl_d6", "class": "Material",
            "Stages": [{
                "colorMap": tex,
                "diffuseColor": [1, 1, 1, 1],
                "specular": [0.45, 0.45, 0.45, 1.0],
                "specularPower": 24,
                "pixelSpecular": True,
            }, {}, {}, {}],
            "doubleSided": False,
        }
        with open(mats_path, "w", encoding="utf-8") as fh:
            json.dump(mats, fh, indent=2)
            fh.write("\n")
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("pl_d6 png: %s: %s", type(e).__name__, e)
        return None

    # Local frame: face looks toward -Y; plate 0.6×0.6 m from z0..z1
    half, z0, z1 = 0.30, 1.85, 2.45
    yf, yb, pr = -0.020, 0.020, 0.025
    verts, uvs, tris, tmat = [], [], [], []

    def add_post():
        i0 = len(verts)
        for x, y, z in ((-pr, -pr, 0.0), (pr, -pr, 0.0), (pr, pr, 0.0), (-pr, pr, 0.0),
                        (-pr, -pr, z0), (pr, -pr, z0), (pr, pr, z0), (-pr, pr, z0)):
            verts.append([x, y, z])
            uvs.append([0.0, 0.0])
        for a, b, c in ((0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
                        (3, 0, 4), (3, 4, 7), (4, 5, 6), (4, 6, 7)):
            tris.append([i0 + a, i0 + b, i0 + c])
            tmat.append(1)

    def add_plate(y, mat, reverse=False):
        # Collada UVs (v up): bottom-left (0,0) … top-left (0,1) — cdae flips v for the engine
        corners = [(-half, z0, 0.0, 0.0), (half, z0, 1.0, 0.0),
                   (half, z1, 1.0, 1.0), (-half, z1, 0.0, 1.0)]
        i0 = len(verts)
        for x, z, uu, vv in corners:
            verts.append([x, y, z])
            uvs.append([uu, vv])
        if reverse:
            tris.extend([[i0, i0 + 3, i0 + 1], [i0 + 1, i0 + 3, i0 + 2]])
        else:
            tris.extend([[i0, i0 + 1, i0 + 2], [i0, i0 + 2, i0 + 3]])
        tmat.extend([mat, mat])

    add_post()
    add_plate(yf, 0)                 # front: D-6 texture
    add_plate(yb, 1, reverse=True)   # back: steel grey
    try:
        cdae.write(path, np.asarray(verts, np.float64), np.asarray(tris, np.int64),
                   uvs=np.asarray(uvs, np.float64),
                   material=["bne_pl_d6", "bne_eui_steel"],
                   tri_materials=np.asarray(tmat, np.int64), object_name="pl_d6")
        with open(ver, "w", encoding="utf-8") as fh:
            fh.write(D6_MESH_VER)
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("pl_d6 asset: %s: %s", type(e).__name__, e)
        return None
    return path


U5A_MESH_VER = "2"  # 2: yellow base + steel pole + textured C-9 at D-6 height


def ensure_u5a_asset(force=False):
    """Write pl_u5a.cdae: yellow U-5a base + steel pole + C-9 disc (PNG face, steel back)."""
    root = os.path.join(os.path.dirname(__file__), "..", "mod", "beamng_earth", "levels", "beamng_earth",
                        "art", "shapes", "beamngEarth", "europe_infrastructure")
    root = os.path.normpath(root)
    path = os.path.join(root, "bne_pl_u5a.cdae")
    ver = os.path.join(root, "bne_pl_u5a.meshver")
    ver_ok = os.path.isfile(ver) and open(ver, encoding="utf-8").read().strip() == U5A_MESH_VER
    if os.path.isfile(path) and not force and ver_ok:
        return path
    try:
        import cdae
    except Exception:
        return None
    if not _ensure_c9_material(root):
        return None

    # --- yellow U-5a base (short) ---
    n, r_post, r_base = 16, 0.11, 0.16
    base_h = U5A_BASE_H_M
    bands = [(0.12, 0.18), (0.22, 0.28)]
    ang = np.linspace(0, 2 * math.pi, n, endpoint=False)
    cs, sn = dnp.cos(ang), dnp.sin(ang)
    verts, uvs, tris, mats = [], [], [], []

    def ring(z, r):
        return [[float(r * cs[i]), float(r * sn[i]), float(z)] for i in range(n)]

    def add_tube(z0, z1, r0, r1, mat):
        i0 = len(verts)
        verts.extend(ring(z0, r0))
        verts.extend(ring(z1, r1))
        uvs.extend([[0.0, 0.0]] * (2 * n))
        for i in range(n):
            j = (i + 1) % n
            tris.append([i0 + i, i0 + j, i0 + n + j])
            tris.append([i0 + i, i0 + n + j, i0 + n + i])
            mats.extend([mat, mat])

    def add_disc(z, r, mat, up=True):
        i0 = len(verts)
        verts.append([0.0, 0.0, float(z)])
        uvs.append([0.0, 0.0])
        verts.extend(ring(z, r))
        uvs.extend([[0.0, 0.0]] * n)
        for i in range(n):
            j = (i + 1) % n
            tris.append([i0, i0 + 1 + i, i0 + 1 + j] if up else [i0, i0 + 1 + j, i0 + 1 + i])
            mats.append(mat)

    add_disc(0.0, r_base, 0, up=False)
    add_tube(0.0, 0.08, r_base, r_base, 0)
    add_tube(0.08, 0.12, r_base, r_post, 0)
    cuts = [0.12] + [x for ab in bands for x in ab] + [base_h]
    for k in range(len(cuts) - 1):
        z0, z1 = cuts[k], cuts[k + 1]
        if z1 - z0 < 1e-4:
            continue
        is_band = any(abs(z0 - a) < 1e-6 and abs(z1 - b) < 1e-6 for a, b in bands)
        add_tube(z0, z1, r_post, r_post, 1 if is_band else 0)

    # --- steel pole (same thin post as D-6) up to the C-9 plate ---
    pr = 0.025
    z_pole0, z_pole1 = base_h - 0.02, C9_PLATE_Z0
    i0 = len(verts)
    for x, y, z in ((-pr, -pr, z_pole0), (pr, -pr, z_pole0), (pr, pr, z_pole0), (-pr, pr, z_pole0),
                    (-pr, -pr, z_pole1), (pr, -pr, z_pole1), (pr, pr, z_pole1), (-pr, pr, z_pole1)):
        verts.append([x, y, z])
        uvs.append([0.0, 0.0])
    for a, b, c in ((0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
                    (3, 0, 4), (3, 4, 7), (4, 5, 6), (4, 6, 7)):
        tris.append([i0 + a, i0 + b, i0 + c])
        mats.append(2)  # steel

    # --- C-9 disc at D-6 plate height: textured front, steel back ---
    nd, r = 28, C9_DISC_R
    zc = 0.5 * (C9_PLATE_Z0 + C9_PLATE_Z1)
    yf, yb = -0.018, 0.018
    dang = np.linspace(0, 2 * math.pi, nd, endpoint=False)

    def add_c9_face(y, mat, reverse=False):
        i0 = len(verts)
        # centre + rim; UV: circle mapped into [0,1]^2
        verts.append([0.0, y, zc])
        uvs.append([0.5, 0.5])
        for a in dang:
            verts.append([r * dmath.cos(a), y, zc + r * dmath.sin(a)])
            uvs.append([0.5 + 0.5 * dmath.cos(a), 0.5 + 0.5 * dmath.sin(a)])
        for i in range(nd):
            j = (i + 1) % nd
            if reverse:
                tris.append([i0, i0 + 1 + j, i0 + 1 + i])
            else:
                tris.append([i0, i0 + 1 + i, i0 + 1 + j])
            mats.append(mat)

    add_c9_face(yf, 3)                 # front: bne_pl_c9 texture
    add_c9_face(yb, 2, reverse=True)   # back: steel

    P = np.asarray(verts, np.float64)
    UV = np.asarray(uvs, np.float64)
    try:
        os.makedirs(root, exist_ok=True)
        cdae.write(path, P, np.asarray(tris, np.int64), uvs=UV,
                   material=["bne_eui_yellow", "bne_eui_white", "bne_eui_steel", "bne_pl_c9"],
                   tri_materials=np.asarray(mats, np.int64), object_name="pl_u5a")
        with open(ver, "w", encoding="utf-8") as fh:
            fh.write(U5A_MESH_VER)
    except Exception as e:
        logging.getLogger("earthd.refugeislands").debug("pl_u5a asset: %s: %s", type(e).__name__, e)
        return None
    return path


def gap_crosswalks(crosswalks, gaps):
    """Split painted crosswalks that overlap a refuge gap into two halves (kerb to island edge)."""
    if not gaps or not crosswalks:
        return crosswalks
    out = []
    for cw in crosswalks:
        if cw.get("stop") or not cw.get("paint", True):
            out.append(cw)
            continue
        a, b = np.asarray(cw["a"], np.float64), np.asarray(cw["b"], np.float64)
        mid = 0.5 * (a + b)
        ab = b[:2] - a[:2]
        span = float(dnp.hypot(*ab))
        if span < 1e-3:
            out.append(cw)
            continue
        u = ab / span
        hit = None
        for cx, cy, half in gaps:
            if math.hypot(mid[0] - cx, mid[1] - cy) <= span / 2 + 0.5:
                hit = half
                break
        if hit is None:
            out.append(cw)
            continue
        p1, p2 = mid.copy(), mid.copy()
        p1[:2] = mid[:2] - u * hit
        p2[:2] = mid[:2] + u * hit
        if float(dnp.dot(a[:2] - mid[:2], -u)) >= float(dnp.dot(b[:2] - mid[:2], -u)):
            near_a, near_b = p1, p2
        else:
            near_a, near_b = p2, p1
        if float(dnp.hypot(*(a[:2] - near_a[:2]))) > 0.4:
            out.append(dict(cw, a=a, b=near_a))
        if float(dnp.hypot(*(b[:2] - near_b[:2]))) > 0.4:
            out.append(dict(cw, a=near_b, b=b))
    return out
