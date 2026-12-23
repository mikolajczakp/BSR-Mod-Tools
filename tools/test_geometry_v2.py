"""Run with python -B BSR_ModTools/tools/test_geometry_v2.py."""
import math
import unittest

import bsr_geometry_v2 as V
import bsr_geometry_compare as B
import bsr_track_gen as T


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.layout = T.Layout("rectangle", [(0,0),(60,0),(60,30),(0,30)])
        self.profile = V.Profile(left=2.,right=1.)

    def test_dimensions_and_periodicity(self):
        w = V.build(self.layout,self.profile,10)
        self.assertFalse(w.errors)
        self.assertAlmostEqual(w.axis.length,100+20*math.pi)
        self.assertEqual(w.axis.at(0),w.axis.at(w.axis.length))
        for i in range(len(w.stations)):
            a,b,c,d = w.vertices[4*i:4*i+4]
            for p,q,width in [(a,b,1),(b,c,6),(c,d,2)]:
                self.assertAlmostEqual(math.dist(p,q),width)

    def test_radius_refused(self):
        self.assertIn("radius_too_small", V.build(self.layout,self.profile,4).errors)
        with self.assertRaisesRegex(ValueError,"overlap"):
            V.build(self.layout,self.profile,16)

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            V.build(self.layout,V.Profile(-1,1))
        self.layout.ctrl[1] = self.layout.ctrl[0]
        with self.assertRaises(ValueError):
            V.build(self.layout,self.profile)

    def test_hole_detection(self):
        w = V.build(self.layout,self.profile,10)
        w.faces.pop()
        w.verify()
        self.assertIn("open_seam",w.errors)
        self.assertIn("coverage",w.errors)

    def test_inverted_face(self):
        w = V.build(self.layout,self.profile,10)
        w.faces[0] = w.faces[0][::-1]
        w.verify()
        self.assertIn("fold",w.errors)

    def test_regression_cases(self):
        before = T.GATES,T.GATE_SHIFT
        records,plots = B.compare(B.ROOT)
        self.assertEqual(before,(T.GATES,T.GATE_SHIFT))
        self.assertEqual(len(records),9)
        for rec,(_,original,w) in zip(records,plots):
            with self.subTest(case=rec["name"]):
                self.assertFalse(w.errors,w.errors)
                self.assertLess(w.area_error,1e-5)
                self.assertGreater(rec["codecs"]["ground"],0)
                self.assertLess(rec["codecs"]["max_rounding_m"],.00002)
                self.assertEqual(rec["fillets"]["shoulders"],[round(rec["shoulder"],4)]*2)
                self.assertAlmostEqual(rec["fillets"]["road_min"],rec["width"])
                if rec["name"]=="moj_tor":
                    self.assertIn("fold",original.errors)
                if rec["name"]=="Bottom_Gear":
                    self.assertEqual(len(w.corners),4)
                    self.assertFalse(any(w.deck))
                if w.axis.bridge_zones:
                    self.assertTrue(any(w.deck))
                    self.assertGreaterEqual(w.min_gap,T.BRIDGE_CLEAR-.002)


if __name__=="__main__":
    unittest.main(verbosity=2)
