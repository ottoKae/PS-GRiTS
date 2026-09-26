import unittest

import numpy as np
from pyproj import Geod, Transformer
from shapely.geometry import Polygon, box

from psgrits.scene_area import area_weights, summarize_class_areas


class SceneAreaTest(unittest.TestCase):
    def setUp(self):
        self.x, self.y = Transformer.from_crs(4326, 3857, always_xy=True).transform(114, 30)
        self.grid = {"crs": "EPSG:3857", "transform": [1, 0, self.x, 0, -1, self.y],
                     "width": 2, "height": 2}

    def test_ground_area_fraction_zero_class_and_unknown(self):
        geom = box(self.x, self.y - 2, self.x + 1.5, self.y)
        weights = area_weights(self.grid, geom, geometry_crs=3857)
        # At 30 N, Web Mercator's one projected square metre is ~0.7475 m2.
        self.assertAlmostEqual(weights["weights_m2"][0, 0], 0.7475, places=3)
        np.testing.assert_allclose(weights["fraction"][:, 1], 0.5, atol=2e-6)
        labels = np.ma.array([[0, 1], [0, 1]], mask=[[False, False], [False, True]])
        valid = np.array([[True, False], [True, True]])
        result = summarize_class_areas(weights, labels, analysis_valid=valid, class_values=[0, 1])
        self.assertGreater(result["class_area_m2"][0], 1.49)
        self.assertEqual(result["class_area_m2"][1], 0)
        self.assertGreater(result["unknown_area_m2"], 0.37)
        self.assertGreater(result["unclassified_valid_area_m2"], 0.37)
        self.assertAlmostEqual(result["requested_area_m2"],
                               result["valid_area_m2"] + result["unknown_area_m2"], places=6)
        unknown_validity = np.ma.array(np.ones((2, 2), dtype=bool), mask=[[False, True], [False, True]])
        masked = summarize_class_areas(weights, labels, analysis_valid=unknown_validity, class_values=[0, 1])
        self.assertEqual(masked["class_area_m2"][1], 0)
        self.assertGreater(masked["unknown_area_m2"], 0.74)

    def test_hole_and_split_ownership_agree_with_geodesic_reference(self):
        shell = box(self.x, self.y - 2, self.x + 2, self.y)
        hole = box(self.x + 0.5, self.y - 1.5, self.x + 1.5, self.y - 0.5)
        geom = Polygon(shell.exterior.coords, [hole.exterior.coords])
        full = area_weights(self.grid, geom, geometry_crs=3857, edge_step_m=0.25)
        inverse = Transformer.from_crs(3857, 4326, always_xy=True)
        def reference(ring):
            x, y = zip(*ring.coords)
            lon, lat = inverse.transform(x, y)
            return abs(Geod(ellps="WGS84").polygon_area_perimeter(lon, lat)[0])
        expected = reference(shell.exterior) - reference(hole.exterior)
        self.assertAlmostEqual(full["represented_area_m2"], expected, delta=2e-5)
        west = box(self.x, self.y - 2, self.x + 1, self.y)
        east = box(self.x + 1, self.y - 2, self.x + 2, self.y)
        parts = [area_weights(self.grid, geom, geometry_crs=3857, owned_geometry=part)
                 for part in (west, east)]
        self.assertAlmostEqual(sum(p["represented_area_m2"] for p in parts), expected, delta=2e-5)
        np.testing.assert_allclose(parts[0]["weights_m2"] + parts[1]["weights_m2"],
                                   full["weights_m2"], atol=2e-5)

    def test_outside_window_stays_in_denominator_and_bad_inputs_fail(self):
        geom = box(self.x, self.y - 2, self.x + 3, self.y)
        weights = area_weights(self.grid, geom, geometry_crs=3857, window=(0, 0, 1, 1))
        result = summarize_class_areas(weights, np.zeros((1, 1), dtype=int),
                                       analysis_valid=np.ones((1, 1), dtype=bool), class_values=[0])
        self.assertGreater(result["unknown_area_m2"], result["valid_area_m2"] * 4.9)
        with self.assertRaisesRegex(MemoryError, "max_pixels"):
            area_weights(self.grid, geom, geometry_crs=3857, max_pixels=3)
        with self.assertRaisesRegex(ValueError, "Project geometry"):
            area_weights(self.grid, geom, geometry_crs=4326)
        with self.assertRaisesRegex(ValueError, "distinct"):
            summarize_class_areas(weights, np.zeros((1, 1), dtype=int),
                                  analysis_valid=np.ones((1, 1), dtype=bool), class_values=[0, 0])

    def test_utm_three_metres_are_not_exactly_nine_square_metres(self):
        grid = {"crs": "EPSG:32617", "transform": [3, 0, 500000, 0, -3, 1000000],
                "width": 1, "height": 1}
        geometry = box(500000, 999997, 500003, 1000000)
        weights = area_weights(grid, geometry, geometry_crs=32617)
        self.assertGreater(weights["weights_m2"][0, 0], 9.006)
        self.assertLess(weights["weights_m2"][0, 0], 9.009)
        with self.assertRaisesRegex(MemoryError, "max_vertices"):
            area_weights(grid, geometry, geometry_crs=32617, max_vertices=5)


if __name__ == "__main__":
    unittest.main()
