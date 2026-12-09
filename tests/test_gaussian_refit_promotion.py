"""Failure-mode checks for Gaussian article replacement and scientific claims."""
import csv
import copy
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
    @staticmethod
    def mc_fixture():
        def summaries(n, seed):
            return [dict(score_scale=s, method=m, horizon_days=h, mean_crps=1.0, n_draws=n, seed=seed)
                    for s in ("log1p_cms", "raw_cms") for m in ("production_quantile_grid", "empirical_distribution", "seven_quantile_grid") for h in (8,28)]
        def comparisons():
            return [dict(score_scale=r["score_scale"], method=r["method"], horizon_days=r["horizon_days"],
                         smaller_draws=4096, larger_draws=8192, mean_crps_smaller=1., mean_crps_larger=1.,
                         absolute_difference=0., relative_difference=0.) for r in summaries(4096,777)]
        plan = dict(cases=[dict(run_id="case_"+str(i)) for i in range(15)], verification_truth=dict(copied_sha256="truth"))
        freeze = dict(campaign_sha256="campaign", source=dict(files={"R/environmetrics/02_helpers_core.R":"helper", "scripts/check_gaussian_refit_monte_carlo.R":"script"}))
        followup = dict(state="complete", accepted=15, all_frozen_mc_and_actual_cache_checks_completed=True)
        common = dict(completed=True, campaign_sha256="campaign", core_helper_sha256="helper", verification_truth_sha256="truth")
        frozen = dict(**common, successful_cases=15,requested_cases=15,skipped_cases={},script_sha256="script",cases={})
        actual = dict(**common, source_mc_sha256="frozen_report", runtime_script_sha256="runtime_script",cases={})
        acceptances, predictions = {}, {}
        for case in plan["cases"]:
            rid=case["run_id"]
            predictions[rid]=dict(family="ndlm_main_drop",cutoff="20221225",seed=777,draws=4096,
                                  prediction_path="/unavailable/"+rid+".rds",prediction_sha256="cache",target_dates=["2022-12-26"],predictive_method="gaussian_variational_scale_mixture")
            acceptances[rid]=dict(fit_sha256="fit",fit_path="/unavailable/"+rid+".RData",score_summary=[dict(horizon_days=28,mean_crps=1.)])
            samples={}
            for name,n,seed in (("base",4096,777),("larger",8192,12345)):
                samples[name]=dict(n_draws=n,seed=seed,summary=summaries(n,seed),forecast_draw_control=dict(requested=n,actual=n,seed=seed,resample=True,cache_used=False),predictive_method="gaussian_variational_scale_mixture",independent_identity_max_relative_error=0.)
            frozen["cases"][rid]=dict(computation_completed=True,primary_change_at_most_one_percent=True,fit_sha256="fit",fit_path=acceptances[rid]["fit_path"],verification_dates=predictions[rid]["target_dates"],family="ndlm_main_drop",cutoff="20221225",samples=samples,escalated_to_16384=False,comparisons={"4096_vs_8192":comparisons()})
            actual["cases"][rid]=dict(completed=True,exact_regeneration_identical=True,actual_primary_change_at_most_one_percent=True,fit_sha256="fit",actual_cache_path=predictions[rid]["prediction_path"],actual_cache_sha256="cache",actual_seed=777,actual_summary=summaries(4096,777),comparisons={"actual4096_vs_8192":comparisons()})
        return [plan,freeze,followup,frozen,actual,acceptances,predictions,"frozen_report","runtime_script"]

    def test_monte_carlo_gate_binds_stability_and_actual_prediction_identity(self):
        args=self.mc_fixture()
        self.assertTrue(promotion.monte_carlo_acceptance(*args)["passed"])
        for which,field,value in ((4,"actual_seed",20221225),(4,"exact_regeneration_identical",False),(3,"primary_change_at_most_one_percent",False)):
            changed=copy.deepcopy(args);changed[which]["cases"]["case_0"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):promotion.monte_carlo_acceptance(*changed)
        changed=copy.deepcopy(args);changed[4]["source_mc_sha256"]="wrong"
        with self.assertRaisesRegex(ValueError,"source or frozen-report"):promotion.monte_carlo_acceptance(*changed)
        changed=copy.deepcopy(args);changed[3]["cases"]["case_0"]["comparisons"]["4096_vs_8192"][0]["relative_difference"]=.5
        with self.assertRaisesRegex(ValueError,"disagrees"):promotion.monte_carlo_acceptance(*changed)
        changed=copy.deepcopy(args)
        for r in changed[3]["cases"]["case_0"]["samples"]["larger"]["summary"]:r["mean_crps"]=2.
        for r in changed[3]["cases"]["case_0"]["comparisons"]["4096_vs_8192"]:r.update(mean_crps_larger=2.,absolute_difference=1.,relative_difference=.5)
        with self.assertRaisesRegex(ValueError,"stability exceeds"):promotion.monte_carlo_acceptance(*changed)

    def test_retained_monte_carlo_checks_work_without_original_run_storage(self):
        args=self.mc_fixture();plan,freeze,followup,frozen,actual,accepted,predictions,_,_=args
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);proof=base/"workflow_acceptance";proof.mkdir()
            for name in ("acceptance","predictions"):(proof/name).mkdir()
            promotion.dump(proof/"campaign.json",plan);freeze["campaign_sha256"]=promotion.sha(proof/"campaign.json")
            files={}
            for key,content in (("truth",b"fixture truth"),("frozen_script",b"fixture frozen script"),("actual_script",b"fixture actual script")):
                p=proof/(key+".txt");p.write_bytes(content);files[key]=dict(snapshot_relpath=str(p.relative_to(base)),sha256=promotion.sha(p))
            plan["verification_truth"]["copied_sha256"]=files["truth"]["sha256"];promotion.dump(proof/"campaign.json",plan)
            freeze["campaign_sha256"]=promotion.sha(proof/"campaign.json");freeze["source"]["files"]["scripts/check_gaussian_refit_monte_carlo.R"]=files["frozen_script"]["sha256"]
            promotion.dump(proof/"source_freeze.json",freeze)
            for r in (frozen,actual):r.update(campaign_sha256=freeze["campaign_sha256"],verification_truth_sha256=files["truth"]["sha256"])
            frozen["script_sha256"]=files["frozen_script"]["sha256"];promotion.dump(proof/"frozen.json",frozen)
            actual.update(source_mc_sha256=promotion.sha(proof/"frozen.json"),runtime_script_sha256=files["actual_script"]["sha256"])
            for key,value in (("followup",followup),("frozen",frozen),("actual",actual)):
                p=proof/(key+".json");promotion.dump(p,value);files[key]=dict(snapshot_relpath=str(p.relative_to(base)),sha256=promotion.sha(p))
            for rid in accepted:
                promotion.dump(proof/"acceptance"/(rid+".json"),accepted[rid]);promotion.dump(proof/"predictions"/(rid+".json"),predictions[rid])
            evidence=promotion.monte_carlo_acceptance(plan,freeze,followup,frozen,actual,accepted,predictions,files["frozen"]["sha256"],files["actual_script"]["sha256"])
            source=dict(sources=[dict(run_id=rid) for rid in accepted],monte_carlo=dict(files=files,acceptance=evidence))
            promotion.check_monte_carlo_bundle(base,source)
            (proof/"actual.json").write_text("{}")
            with self.assertRaisesRegex(ValueError,"evidence changed"):promotion.check_monte_carlo_bundle(base,source)

    def test_variational_residuals_accept_r_array_or_named_object(self):
        for value in ([1e-9, 2.5e-7], {"sigma": 1e-9, "forecast_covariance": 2.5e-7}):
            promotion.accepted_factor_residual({"factor_update_residual": value, "residual_threshold": .001}, "ndlm_main_drop")
        promotion.accepted_factor_residual({"factor_update_residual": None}, "ndlm_univar_keep")
        for value in ([1e-9], [1e-9, float("nan")], [1e-9, .002], [True, 0], None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "factor-update residuals"):
                promotion.accepted_factor_residual({"factor_update_residual": value, "residual_threshold": .001}, "ndlm_main_keep")

    def test_portable_gate_requires_exact_accepted_distribution_lineage(self):
        with tempfile.TemporaryDirectory() as d:
            campaign = Path(d)
            directory = campaign / "control/portable_forecasts"; directory.mkdir(parents=True)
            for name in ("acceptance", "predictions"):
                (campaign / "control" / name).mkdir()
            cases = []
            for i in range(15):
                rid = "case_" + str(i)
                path = directory / (rid + ".rds"); path.write_bytes(b"fixture distribution")
                meta_path = directory / (rid + ".json")
                prediction = dict(family="ndlm_main_drop", cutoff="20221225", predictive_method="gaussian_variational_scale_mixture",
                                  target_dates=["2022-12-26"], draws=4096, seed=777,
                                  prediction_path=str(campaign / (rid + "_cache.rds")), prediction_sha256="cache_hash")
                acceptance = dict(fit_path=str(campaign / (rid + "_fit.RData")), fit_sha256="fit_hash")
                metadata = dict(run_id=rid, verification_status="passed", exact_production_cache_regeneration_identical=True,
                                full_fit_loaded_for_regeneration=False, historical_arrays_included=False,
                                family=prediction["family"], cutoff=prediction["cutoff"], internal_scale="log1p_cms",
                                sample_dependence="marginal_per_lead", prediction_method=prediction["predictive_method"],
                                forecast_dates=prediction["target_dates"], production_draws=4096, production_seed=777,
                                portable_path=str(path), portable_sha256=promotion.sha(path), portable_bytes=path.stat().st_size,
                                source_fit_path=acceptance["fit_path"], source_fit_sha256="fit_hash",
                                actual_cache_path=prediction["prediction_path"], actual_cache_sha256="cache_hash")
                promotion.dump(meta_path, metadata)
                promotion.dump(campaign / "control/acceptance" / (rid + ".json"), acceptance)
                promotion.dump(campaign / "control/predictions" / (rid + ".json"), prediction)
                cases.append(dict(run_id=rid, portable_path=str(path), portable_sha256=promotion.sha(path),
                                  portable_bytes=path.stat().st_size, metadata_path=str(meta_path), metadata_sha256=promotion.sha(meta_path)))
            status = dict(state="complete", accepted=15, exported_verified=15, historical_arrays_included=False,
                          all_exact_regeneration_without_full_fit=True, cases=cases)
            promotion.dump(directory / "status.json", status)
            expected = {r["run_id"] for r in cases}
            self.assertEqual(set(promotion.portable_distributions(campaign, expected)), expected)
            status["state"] = "monitoring"; promotion.dump(directory / "status.json", status)
            with self.assertRaisesRegex(ValueError, "Fifteen verified"):
                promotion.portable_distributions(campaign, expected)
            status["state"] = "complete"
            changed = Path(cases[0]["metadata_path"])
            metadata = json.loads(changed.read_text()); metadata["actual_cache_sha256"] = "different_cache"
            promotion.dump(changed, metadata); cases[0]["metadata_sha256"] = promotion.sha(changed)
            promotion.dump(directory / "status.json", status)
            with self.assertRaisesRegex(ValueError, "source differs"):
                promotion.portable_distributions(campaign, expected)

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
        self.assertIn("Over eight days, N-M-T1 has the lowest pooled transformed-scale CRPS", main)
        self.assertEqual(evidence["gaussian_transfer_28day_improvement_origins"], 5)
        self.assertIn("Student-$t$", appendix)
        self.assertIn("For the AL and exAL models, the approximation separates", main)
        self.assertIn("U denotes gauge-only historical observations", main)
        self.assertIn("U forecasts propagate the gauge state using the supplied covariate paths; M forecasts also condition on available product members.", main)
        self.assertIn("source-inclusive (M) historical observations", appendix)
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
            (root / "config/publication_authority.json").write_text('{"kind":"gaussian_correctness_refit"}')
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
