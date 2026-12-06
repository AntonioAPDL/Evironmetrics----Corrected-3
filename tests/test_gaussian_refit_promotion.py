"""Failure-mode checks for Gaussian article replacement and scientific claims."""
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("gaussian_promotion", ROOT / "scripts/promote_gaussian_refits.py")
promotion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(promotion)
import active_publication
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
        self.assertIn("at none of the five origins over 28 days", main)
        self.assertIn("at all five origins over 28 days and all five origins over eight days", main)
        self.assertIn("N-U-T1 4,096", main)
        self.assertEqual(evidence["gaussian_transfer_28day_improvement_origins"], 5)
        self.assertIn("Student-$t$", appendix)
        self.assertIn("For the AL and exAL models, the approximation separates", main)
        self.assertNotIn("N-M-T1 is worse than N-M-T0 at every origin", main)

    def test_read_only_checks_cannot_refresh_sources(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "read-only check"):
                compact.run(Path(d), check=True, refresh_sources=True)

    def test_bayesian_winner_count_excludes_raw_products(self):
        rows = promotion.read(ROOT / "artifacts/comment2_revision/external_baselines/by_origin_horizon.csv")
        for r in rows:
            if r["model"] == "RAW-GLOFAS" and r["horizon_days"] == "28":
                r["mean_crps"] = "0.000000001"
        dims = {(c,m): {"n_values_nominal": "4096"} for c in promotion.CUTOFFS for m in promotion.GAUSSIAN}
        with tempfile.TemporaryDirectory() as d:
            fixture = Path(d)
            for name in ("wileyNJD-APA.tex", "appendices.tex"):
                archived = ROOT / promotion.BASE / ("previous_" + name)
                (fixture / name).write_bytes((archived if archived.is_file() else ROOT / name).read_bytes())
            main, _, evidence = promotion.revised_claims(fixture, rows, dims)
        self.assertEqual(evidence["exAL_M_T1_28day_minimum_origins"], 0)
        self.assertEqual(evidence["exAL_M_T1_28day_bayesian_minimum_origins"], 5)
        self.assertIn("among the nine Bayesian variants at all five origins", main)
        self.assertIn("advantage over raw GloFAS and EMOS", main)
        self.assertNotIn("raw NWS leads at the two winter", main)
        self.assertIn("raw NWS improves on exAL-M-T1 over eight days in December 2021 and December 2022", main)

    def test_active_refresh_uses_current_validated_inputs_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / "config").mkdir()
            (root / "config/publication_authority.json").write_text("{}")
            with mock.patch.object(active_publication.subprocess, "run") as run:
                self.assertTrue(active_publication.refresh_active_authority(root, check=True))
            args = [call.args[0] for call in run.call_args_list]
            self.assertEqual(len(args), 4)
            self.assertIn("--check-sources", args[0])
            self.assertIn("--check", args[1])
            self.assertTrue(all(not any("refresh_he2_manifest_snapshot" in str(x) or "comment2_revision.py" in str(x) for x in a) for a in args))
            with mock.patch.object(active_publication.subprocess, "run") as run:
                self.assertTrue(active_publication.refresh_active_authority(root))
            self.assertNotIn("--check", run.call_args_list[1].args[0])

    def test_inactive_refresh_leaves_historical_route_available(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(active_publication.subprocess, "run") as run:
            self.assertFalse(active_publication.refresh_active_authority(Path(d)))
            run.assert_not_called()

    def test_public_refresh_entrypoints_route_before_legacy_writes(self):
        for name in ("refresh_all_generated_assets", "refresh_he2_manifest_snapshot", "build_generated_table_includes", "refresh_exal_m_t1_generated_assets"):
            with self.subTest(entrypoint=name), tempfile.TemporaryDirectory() as d:
                spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
                entry = importlib.util.module_from_spec(spec); spec.loader.exec_module(entry)
                with mock.patch.object(entry, "refresh_active_authority", return_value=True) as route, mock.patch.object(sys, "argv", [name, "--article-root", d]):
                    entry.main()
                route.assert_called_once_with(Path(d).resolve())


if __name__ == "__main__":
    unittest.main()
