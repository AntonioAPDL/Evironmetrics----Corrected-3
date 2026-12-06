"""Failure-mode checks for Gaussian article replacement and scientific claims."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gaussian_promotion", ROOT / "scripts/promote_gaussian_refits.py")
promotion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(promotion)
CSPEC = importlib.util.spec_from_file_location("compact_refit", ROOT / "scripts/compact_publication.py")
compact = importlib.util.module_from_spec(CSPEC)
CSPEC.loader.exec_module(compact)


class GaussianPromotionTests(unittest.TestCase):
    def test_incomplete_campaign_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "runs").mkdir()
            with self.assertRaisesRegex(ValueError, "campaign plan is required"):
                promotion.discover(Path(d))

    def test_quantile_row_changes_are_rejected(self):
        before = [{"model": "exAL-M-T1", "score": "1"}, {"model": "N-M-T1", "score": "2"}]
        promotion.preserved(before, [before[0], {"model": "N-M-T1", "score": "0.3"}], "test")
        with self.assertRaisesRegex(ValueError, "Non-Gaussian"):
            promotion.preserved(before, [{"model": "exAL-M-T1", "score": "1.0000001"}, before[1]], "test")

    def test_new_authority_requires_verified_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "config").mkdir()
            (root / "config/publication_authority.json").write_text(json.dumps({"schema": 1, "kind": "unrecognized"}))
            with self.assertRaisesRegex(ValueError, "Unknown current"):
                compact.effective_inputs(root)

    def test_historical_root_resolves_original_sources(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(compact.effective_inputs(Path(d)), compact.INPUTS)

    def test_claims_follow_changed_gaussian_scores(self):
        rows = promotion.read(ROOT / "artifacts/comment2_revision/external_baselines/by_origin_horizon.csv")
        for r in rows:
            if r["model"] == "N-M-T1":
                r["mean_crps"] = "0.000001"
            if r["model"] == "N-M-T0":
                r["mean_crps"] = "0.000002"
        dims = {(c,m): {"n_values_nominal": "4096"} for c in promotion.CUTOFFS for m in promotion.GAUSSIAN}
        with tempfile.TemporaryDirectory() as d:
            fixture = Path(d)
            for name in ("wileyNJD-APA.tex", "appendices.tex"):
                archived = ROOT / promotion.BASE / ("previous_" + name)
                source = archived if archived.is_file() else ROOT / name
                (fixture / name).write_bytes(source.read_bytes())
            main, appendix, evidence = promotion.revised_claims(fixture, rows, dims)
        self.assertIn("at 0 of five origins over 28 days", main)
        self.assertIn("at 5 origins over 28 days and 5 origins over eight days", main)
        self.assertIn("N-U-T1 4,096", main)
        self.assertEqual(evidence["gaussian_transfer_28day_improvement_origins"], 5)
        self.assertIn("Student-$t$", appendix)
        self.assertNotIn("N-M-T1 is worse than N-M-T0 at every origin", main)

    def test_read_only_checks_cannot_refresh_sources(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "read-only check"):
                compact.run(Path(d), check=True, refresh_sources=True)


if __name__ == "__main__":
    unittest.main()
