"""Pedestrian refuge islands at mapped crossings (refugeislands.py)."""
import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import refugeislands  # noqa: E402
import roads  # noqa: E402


def road(fid, cls="tertiary", pts=((0.0, 0.0), (200.0, 0.0)), width=8.0, kind="paved", kmh=50.0,
         oneway=False, lanes=None):
    line = np.c_[np.array(pts, np.float64), np.zeros(len(pts))]
    return fid, roads.Spec(width, kind, True, cls, oneway, kmh=kmh, lanes=lanes), line, 0.0


class Infra:
    def __init__(self, rows):
        n = len(rows)
        self.ids = np.array([str(i) for i in range(n)], object)
        self.attrs = {"class": np.array([r[0] for r in rows], object),
                      "subtype": np.array(["transportation"] * n, object),
                      "tags": np.array([json.dumps(r[2]) for r in rows], object)}
        self.lonlat = np.array([r[1] for r in rows], np.float64)
        self.coord_off, self.ring_off, self.part_off = np.arange(n + 1), np.arange(n + 1), np.arange(n + 1)

    def __len__(self):
        return len(self.ids)


class LandUse:
    """Minimal land_use Features with class + polygon parts."""
    def __init__(self, rows):
        # rows: (class, outer lonlat (k,2))
        n = len(rows)
        self.ids = np.array([str(i) for i in range(n)], object)
        self.attrs = {"class": np.array([r[0] for r in rows], object)}
        coords, part_off, ring_off, coord_off = [], [0], [0], [0]
        for _, outer in rows:
            outer = np.asarray(outer, np.float64)
            coords.append(outer)
            coord_off.append(coord_off[-1] + len(outer))
            ring_off.append(len(coord_off) - 1)
            part_off.append(len(ring_off) - 1)
        self.lonlat = np.vstack(coords) if coords else np.zeros((0, 2))
        self.coord_off = np.array(coord_off)
        self.ring_off = np.array(ring_off)
        self.part_off = np.array(part_off)

    def __len__(self):
        return len(self.ids)

    def parts(self, i):
        a, b = self.part_off[i], self.part_off[i + 1]
        out = []
        for r in range(a, b):
            c0, c1 = self.coord_off[self.ring_off[r]], self.coord_off[self.ring_off[r + 1]]
            out.append([self.lonlat[c0:c1]])
        return out


class Frame:
    def geodetic_to_enu(self, lat, lon, h):
        # 1 deg -> 10 m (test scale); lon->x, lat->y
        return np.asarray(lon) * 10.0, np.asarray(lat) * 10.0, np.asarray(h) if np.shape(h) else 0.0

    def enu_to_geodetic(self, e, n, u):
        return np.asarray(n) / 10.0, np.asarray(e) / 10.0, np.asarray(u)


class TaggedTest(unittest.TestCase):
    def test_crossing_island_yes(self):
        self.assertTrue(refugeislands.tagged({"crossing:island": "yes"}))
        self.assertFalse(refugeislands.tagged({"crossing:island": "no"}))
        self.assertFalse(refugeislands.tagged({"crossing": "uncontrolled"}))

    def test_traffic_calming_island(self):
        self.assertTrue(refugeislands.tagged({"traffic_calming": "island"}))
        self.assertFalse(refugeislands.tagged({"traffic_calming": "choker"}))


class NodesTest(unittest.TestCase):
    def test_reads_tagged_crossing(self):
        got = refugeislands.nodes(Frame(), [Infra([
            ("crossing", (1.0, 2.0), {"crossing:island": "yes"}),
            ("crossing", (3.0, 4.0), {"crossing": "uncontrolled"}),
            ("give_way", (5.0, 6.0), {"traffic_calming": "island"})])])
        self.assertEqual(got, [(10.0, 20.0), (50.0, 60.0)])

    def test_untagged_is_empty(self):
        self.assertEqual(refugeislands.nodes(Frame(), [Infra([
            ("crossing", (1.0, 2.0), {"crossing": "uncontrolled"})])]), [])

    def test_nothing_read_means_none(self):
        self.assertIsNone(refugeislands.nodes(Frame(), [None, None]))
        cell = Infra([("crossing", (1.0, 2.0), {"crossing:island": "yes"})])
        del cell.attrs["tags"]
        self.assertIsNone(refugeislands.nodes(Frame(), [cell]))


class LandTest(unittest.TestCase):
    def test_traffic_island_class(self):
        # lon/lat square ~10 m on the Frame scale (1 deg = 10 m -> 1 unit lon = 10 m; use 0.5 = 5 m)
        sq = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.0, 0.0)]
        rings = refugeislands.land_rings([LandUse([("traffic_island", sq), ("park", sq)])])
        self.assertEqual(len(rings), 1)
        np.testing.assert_allclose(rings[0][0][0], [0.0, 0.0])

    def test_place_polys_emits_pad_and_curb(self):
        # 4 m x 4 m island at origin in ENU: lon/lat = enu/10
        sq = [(-0.2, -0.2), (0.2, -0.2), (0.2, 0.2), (-0.2, 0.2), (-0.2, -0.2)]
        walks, chunks, gaps = refugeislands.place_polys(
            Frame(), lambda la, lo: np.zeros(np.shape(la)), [(np.array(sq), [])],
            (-50, -50, 50, 50))
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["m"], "italy_cobblestone")
        self.assertEqual(chunks[0]["layer"], "mark")
        self.assertEqual(len(walks), 1)
        self.assertEqual(walks[0]["fid"], "refuge")
        self.assertEqual(len(gaps), 1)


class PlaceTest(unittest.TestCase):
    def test_tagged_node_gets_a_pad_and_curb(self):
        walks, chunks, gaps = refugeislands.place([road("a")], [(50.0, 0.0)])
        self.assertEqual(len(walks), 1)
        self.assertEqual(walks[0]["fid"], "refuge")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["layer"], "mark")
        self.assertEqual(len(gaps), 1)
        self.assertAlmostEqual(gaps[0][0], 50.0)

    def test_default_pad_covers_zebra_plus_two_signs(self):
        snaps = refugeislands.snap([road("a", width=8.0)], [(50.0, 0.0)])
        self.assertEqual(len(snaps), 1)
        self.assertAlmostEqual(snaps[0]["along"], refugeislands.ISLAND_ALONG_M)
        self.assertGreaterEqual(snaps[0]["along"],
                                refugeislands.CROSSWALK_W + 2 * refugeislands.U5A_NOSE_MIN_M)
        poly = np.asarray(refugeislands.place_snaps(snaps)[1][0]["poly"], float)
        along = float(np.ptp(poly[:, 0]))  # road along +x
        self.assertAlmostEqual(along, refugeislands.ISLAND_ALONG_M, places=5)

    def test_pad_shrinks_when_neighbours_are_tight(self):
        # ~5.2 m apart: both place, but full 5+5 m pads would overlap → shrink toward MIN
        snaps = refugeislands.snap([road("a", width=8.0)], [(50.0, 0.0), (55.2, 0.0)])
        self.assertEqual(len(snaps), 2)
        self.assertLess(min(s["along"] for s in snaps), refugeislands.ISLAND_ALONG_M - 0.3)
        self.assertGreaterEqual(min(s["along"] for s in snaps), refugeislands.ISLAND_ALONG_MIN_M - 1e-6)

    def test_narrow_road_uses_min_along(self):
        snaps = refugeislands.snap([road("a", width=5.0)], [(50.0, 0.0)])
        self.assertEqual(len(snaps), 1)
        self.assertAlmostEqual(snaps[0]["along"], refugeislands.ISLAND_ALONG_MIN_M)
        self.assertGreaterEqual(snaps[0]["along"], refugeislands.CROSSWALK_W)

    def test_untagged_list_is_nothing(self):
        self.assertEqual(refugeislands.place([road("a")], []), ([], [], []))

    def test_off_the_road_or_on_gravel_or_a_motorway_is_nothing(self):
        self.assertEqual(refugeislands.place([road("a")], [(50.0, 10.0)])[0], [])
        self.assertEqual(refugeislands.place([road("a", kind="gravel")], [(50.0, 0.0)])[0], [])
        self.assertEqual(refugeislands.place([road("a", cls="motorway")], [(50.0, 0.0)])[0], [])


class TaperTest(unittest.TestCase):
    def test_tapers_widen_near_the_island(self):
        import geodesy
        import test_roads as tr
        # real EnuFrame so taper_widths' metre distances match snap ENU
        frame = geodesy.EnuFrame(tr.LAT, tr.LON, 0.0)
        snaps = refugeislands.snap([road("a", cls="primary", width=6.6)], [(50.0, 0.0)])
        by = refugeislands.tapers_by_fid(frame, snaps)
        self.assertIn("a", by)
        lon, lat, target, span = by["a"][0]
        self.assertAlmostEqual(target, 6.6 + roads.LANE_W["primary"], places=5)
        self.assertGreaterEqual(span, 20.0)
        # sample at the island and far along the same latitude
        la, lo, _ = frame.enu_to_geodetic([50.0, 200.0], [0.0, 0.0], [0.0, 0.0])
        ws = roads.taper_widths(6.6, by["a"], np.asarray(lo), np.asarray(la))
        self.assertIsNotNone(ws)
        self.assertAlmostEqual(float(ws[0]), 6.6 + roads.LANE_W["primary"], places=5)
        self.assertAlmostEqual(float(ws[1]), 6.6, places=5)

    def test_hatch_emits_p21_borders_and_chevrons(self):
        snaps = refugeislands.snap([road("a", width=6.6, cls="primary")], [(50.0, 0.0)])
        self.assertFalse(snaps[0]["midlane"])
        hatch = refugeislands.hatch_chunks(snaps)
        self.assertGreater(len(hatch), 8)
        self.assertTrue(all(c.get("m") == "line_white" and c.get("layer") == "mark" for c in hatch))
        borders = [c for c in hatch if abs(float(c["w"]) - refugeislands.HATCH_BORDER_W) < 1e-6]
        chevrons = [c for c in hatch if abs(float(c["w"]) - refugeislands.HATCH_CHEVRON_W) < 1e-6]
        self.assertEqual(len(borders), 4)  # 2 approaches × 2 edges
        self.assertGreaterEqual(len(chevrons), 4)
        # borders taper: first point nearer the tip is narrower than at the island
        b = borders[0]
        n = np.asarray(b["n"], float)
        # distance from centreline grows toward the island end of the polyline
        half0 = abs(float(n[0, 1]))
        half1 = abs(float(n[-1, 1]))
        self.assertNotAlmostEqual(half0, half1, places=2)

    def test_three_lane_skips_taper_and_hatch(self):
        import geodesy
        import test_roads as tr
        frame = geodesy.EnuFrame(tr.LAT, tr.LON, 0.0)
        # width ≈ 3× primary lane → midlane island, no flare / no P-21
        snaps = refugeislands.snap([road("a", cls="primary", width=9.9, lanes=3)], [(50.0, 0.0)])
        self.assertTrue(snaps[0]["midlane"])
        self.assertAlmostEqual(snaps[0]["across"] * 2, refugeislands.ISLAND_ACROSS_MIDLANE_M, places=5)
        self.assertEqual(refugeislands.tapers_by_fid(frame, snaps), {})
        self.assertEqual(refugeislands.hatch_chunks(snaps), [])


class PropsTest(unittest.TestCase):
    def test_pl_gets_u5a_and_d6(self):
        snaps = refugeislands.snap([road("a")], [(50.0, 0.0)])
        rows = refugeislands.props(snaps, country="PL")
        # 2 noses × U-5a(+C-9 baked in) + 2 approaches × D-6
        self.assertEqual(len(rows), 4)
        groups = {r[0] for r in rows}
        self.assertEqual(groups, {refugeislands.BOLLARD_GROUP, refugeislands.D6_GROUP})
        d6 = [r for r in rows if r[0] == refugeislands.D6_GROUP]
        self.assertEqual(len(d6), 2)
        self.assertGreater(min(abs(r[1] - 50.0) for r in d6), refugeislands.CROSSWALK_W / 2)
        bollards = [r for r in rows if r[0] == refugeislands.BOLLARD_GROUP]
        self.assertEqual(len(bollards), 2)
        gap = abs(bollards[0][1] - bollards[1][1])
        self.assertGreaterEqual(gap, refugeislands.CROSSWALK_W)
        self.assertAlmostEqual(bollards[0][6], refugeislands.D6_HEIGHT_M, places=2)

    def test_oneway_gets_one_d6(self):
        snaps = refugeislands.snap([road("a", oneway=True)], [(50.0, 0.0)])
        rows = refugeislands.props(snaps, country="PL")
        self.assertEqual(sum(1 for r in rows if r[0] == refugeislands.D6_GROUP), 1)
        self.assertEqual(sum(1 for r in rows if r[0] == refugeislands.BOLLARD_GROUP), 2)

    def test_other_country_gets_nothing(self):
        snaps = refugeislands.snap([road("a")], [(50.0, 0.0)])
        self.assertEqual(refugeislands.props(snaps, country="DE"), [])
        self.assertEqual(refugeislands.props(snaps, country=None), [])


class CrosswalkTest(unittest.TestCase):
    def test_zebra_kerb_to_kerb_then_gap(self):
        snaps = refugeislands.snap([road("a", width=6.6, cls="primary")], [(50.0, 0.0)])
        cws = refugeislands.crosswalks_from_snaps(snaps)
        self.assertEqual(len(cws), 1)
        half = (6.6 + roads.LANE_W["primary"]) / 2.0
        span = float(np.hypot(*(cws[0]["a"][:2] - cws[0]["b"][:2])))
        self.assertAlmostEqual(span, 2 * half, places=5)
        self.assertEqual(cws[0]["w"], refugeislands.CROSSWALK_W)
        _, _, gaps = refugeislands.place_snaps(snaps)
        out = refugeislands.gap_crosswalks(cws, gaps)
        self.assertEqual(len(out), 2)
        for half_cw in out:
            s = float(np.hypot(*(half_cw["a"][:2] - half_cw["b"][:2])))
            self.assertAlmostEqual(s, half - snaps[0]["across"], places=5)


class GapTest(unittest.TestCase):
    def test_crosswalk_splits_over_the_island(self):
        cw = {"a": np.array([50.0, 4.0, 0.0]), "b": np.array([50.0, -4.0, 0.0]), "w": 3.0}
        out = refugeislands.gap_crosswalks([cw], [(50.0, 0.0, 1.0)])
        self.assertEqual(len(out), 2)
        for half in out:
            span = float(np.hypot(*(half["a"][:2] - half["b"][:2])))
            self.assertAlmostEqual(span, 3.0, places=5)

    def test_far_crosswalk_untouched(self):
        cw = {"a": np.array([10.0, 4.0, 0.0]), "b": np.array([10.0, -4.0, 0.0]), "w": 3.0}
        out = refugeislands.gap_crosswalks([cw], [(50.0, 0.0, 1.0)])
        self.assertEqual(len(out), 1)


class TileTest(unittest.TestCase):
    def tile(self, refuge=None, refuge_land=None):
        import test_roads as tr
        feats = tr.features([[(-300, 2), (600, 2)], [(100, 2), (100, 300)]], ["tertiary", "residential"])
        urban = lambda la, lo: np.ones(np.shape(la), bool)      # noqa: E731
        walks = []
        chunks = roads.build_tile(tr.FRAME, 0, 0, [feats], lambda a, b: np.zeros(np.shape(a)),
                                  urban, walks=walks, refuge=refuge, refuge_land=refuge_land)
        return chunks, walks

    def test_refuge_node_pad_in_chunks(self):
        chunks, walks = self.tile(refuge=[(60.0, 2.0)])
        pads = [c for c in chunks if c.get("m") == "italy_cobblestone" and c.get("layer") == "mark"]
        self.assertTrue(pads, "cobble pad on the mark layer")
        self.assertTrue(any(w.get("fid") == "refuge" for w in walks))

    def test_refuge_paints_zebra_halves(self):
        # road through the tile middle so both zebra halves own their skin (y=2 sits on the south edge)
        import test_roads as tr
        feats = tr.features([[(-300, 80), (600, 80)]], ["tertiary"])
        urban = lambda la, lo: np.ones(np.shape(la), bool)  # noqa: E731
        chunks = roads.build_tile(tr.FRAME, 0, 0, [feats], lambda a, b: np.zeros(np.shape(a)),
                                  urban, walks=[], refuge=[(60.0, 80.0)])
        near = []
        for c in chunks:
            if c.get("m") != "crossing_white":
                continue
            n = np.asarray(c.get("n") or [], float)
            if len(n) and abs(float(n[:, 0].mean()) - 60.0) < 4.0:
                near.append(c)
        self.assertGreaterEqual(len(near), 2, "split zebra over the island at x≈60")

    def test_no_refuge_without_data(self):
        chunks, walks = self.tile()
        self.assertFalse([w for w in walks if w.get("fid") == "refuge"])
        self.assertFalse([c for c in chunks if c.get("m") == "italy_cobblestone" and c.get("layer") == "mark"])


class BlockworkerPathTest(unittest.TestCase):
    """geo_tiles build through blockworker._tile_parts; refuge must be wired there, not only in earthd."""

    def test_tile_parts_emits_refuge_pad(self):
        import threading
        import tempfile
        from types import SimpleNamespace
        import blockworker
        import test_roads as tr

        feats = tr.features([[(-300, 2), (600, 2)]], ["tertiary"])
        # crossing:island on the carriageway at ENU (60, 2)
        la = tr.LAT + 2.0 / tr.M_LAT
        lo = tr.LON + 60.0 / tr.M_LON
        infra = Infra([("crossing", (lo, la), {"crossing:island": "yes", "highway": "crossing"})])
        keys = roads.cells_of_tile(tr.FRAME, 0, 0)
        first = keys[0]

        class MD:
            def cell(self, key, layers=(), kind="demand"):
                layers = set(layers) if layers else set()
                out = {}
                if "roads" in layers and key == first:
                    out["roads"] = feats
                if "infrastructure" in layers and key == first:
                    out["infrastructure"] = infra
                if "land_use" in layers:
                    out["land_use"] = None
                return SimpleNamespace(layers=out)

            def warm(self, needs, kind="demand"):
                return 0

            def side_prefetch(self, keys):
                return None

        class Dem:
            def sample(self, lat, lon, zoom, progress=None):
                return np.full(np.shape(lat), 10.0)

        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        blockworker._s = SimpleNamespace(
            md=MD(), dem=Dem(), widths=None, surface=None, airports=None, sea=None,
            lock=threading.Lock(), cache_dir=cache.name,
            bridges={}, anchor=lambda aid, lat, lon: (None, None))
        mark = lambda *_a, **_k: None  # noqa: E731
        P = blockworker._tile_parts(
            mark, tr.FRAME, (0, 0), 15, None, False, False, True, False, 0.0, None, None,
            None, (1, tr.LAT, tr.LON), (tr.LAT, tr.LON))
        pads = [c for c in P.chunks if c.get("m") == "italy_cobblestone" and c.get("layer") == "mark"]
        self.assertTrue(pads, "blockworker geotile path must place refuge pads")
        self.assertTrue(any(w.get("fid") == "refuge" for w in P.walks))


if __name__ == "__main__":
    unittest.main()
