import unittest

from psgrits.quads import _batch

from tooling.diagnostics.zarr_ab.p5b_20260920.prepare_p5b import (
    build_batches,
    diverse,
    largest_remainder_quotas,
    source_key,
)


class P5bPlanTest(unittest.TestCase):
    def test_selection_and_batches_are_exact_unique_and_loadable(self):
        rows = []
        for index in range(40):
            rows.append({"series_id": "s", "mosaic_id": f"m-{index:02d}",
                         "mosaic_name": f"mosaic_{index:02d}", "quad_id": f"q-{index % 7}",
                         "month": f"2025-{index % 12 + 1:02d}"})
        quotas = largest_remainder_quotas({"early": 13, "late": 27}, 17)
        self.assertEqual(sum(quotas.values()), 17)
        selected = diverse(rows, 17)
        self.assertEqual(len({source_key(row) for row in selected}), 17)
        batches, assignments = build_batches(selected, 6)
        self.assertEqual([batch["quad_months"] for batch in batches], [6, 6, 5])
        self.assertEqual(len(assignments), 17)
        for batch in batches:
            self.assertEqual(_batch(batch["products"]), batch)


if __name__ == "__main__":
    unittest.main()
