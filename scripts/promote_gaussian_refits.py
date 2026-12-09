#!/usr/bin/env python3
"""Import a complete, validated 15-fit Gaussian campaign into an isolated article.

Historical scientific bundles remain immutable. Current tables read a new merged
authority only after every replacement, scoring identity and preservation check
has succeeded. This script never fits a model, generates draws, or pushes Git.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("artifacts/gaussian_refit_revision")
ACTIVE = Path("config/publication_authority.json")
CUTOFFS = ("20210123", "20211112", "20211221", "20220511", "20221225")
FAMILIES = {"ndlm_univar_keep": "N-U-T1", "ndlm_main_drop": "N-M-T0", "ndlm_main_keep": "N-M-T1"}
GAUSSIAN = set(FAMILIES.values())
REDIRECTS = {"aggregate": "comparisons/aggregate.csv", "origin_scores": "comparisons/by_origin_horizon.csv",
             "pooled_scores": "diagnostics/results/summary_pooled.csv", "intervals": "diagnostics/results/interval_summary.csv",
             "interval_cases": "diagnostics/results/intervals_per_case.csv"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(path, rows):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    require(bool(rows), "Cannot write empty scientific table")
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader(); w.writerows(rows)


def dump(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")


def model(row):
    return row.get("model_id", row.get("model", row.get("manuscript_label", "")))


def nong(rows):
    return [r for r in rows if model(r) not in GAUSSIAN]


def preserved(old, new, label):
    require(nong(old) == nong(new), "Non-Gaussian scientific rows changed: " + label)


def key(r):
    return (r["cutoff_date"].replace("-", ""), r["model"], int(r["lead_day"]))


def command(args, cwd):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    subprocess.run([str(a) for a in args], cwd=cwd, env=env, check=True)


def load_yaml(path):
    import yaml
    with Path(path).open() as f:
        return yaml.safe_load(f)


def accepted_factor_residual(acceptance, family):
    """R JSON exports may encode the two residuals as an array or an object."""
    value = acceptance.get("factor_update_residual")
    if family == "ndlm_univar_keep":
        require(value is None, "Conjugate Gaussian model has unexpected factor-update residuals")
        return
    values = list(value.values()) if isinstance(value, dict) else value
    threshold = acceptance.get("residual_threshold")
    require(isinstance(values, list) and len(values) == 2 and
            isinstance(threshold, (int, float)) and not isinstance(threshold, bool) and
            math.isfinite(threshold) and threshold > 0 and
            all(isinstance(v, (int, float)) and not isinstance(v, bool) and
                math.isfinite(v) and 0 <= v <= threshold for v in values),
            "Invalid or incomplete Gaussian factor-update residuals")


def monte_carlo_acceptance(plan, freeze, followup, frozen, actual, acceptances, predictions,
                           frozen_report_sha256, runtime_script_sha256):
    """Shared live/offline gate; completed calculations alone do not imply stability."""
    expected = {r["run_id"] for r in plan["cases"]}
    require(len(expected) == 15 and followup.get("state") == "complete" and
            followup.get("accepted") == 15 and followup.get("all_frozen_mc_and_actual_cache_checks_completed") is True,
            "Monte Carlo follow-up has not completed fifteen cases")
    require(frozen.get("completed") is True and frozen.get("successful_cases") == 15 and
            frozen.get("requested_cases") == 15 and not frozen.get("skipped_cases") and
            set(frozen["cases"]) == expected and actual.get("completed") is True and
            set(actual["cases"]) == expected, "Monte Carlo reports must cover exactly fifteen accepted cases")
    for report in (frozen, actual):
        require(report["campaign_sha256"] == freeze["campaign_sha256"] and
                report["core_helper_sha256"] == freeze["source"]["files"]["R/environmetrics/02_helpers_core.R"] and
                report["verification_truth_sha256"] == plan["verification_truth"]["copied_sha256"],
                "Monte Carlo campaign, forecasting helper or verification truth differs")
    require(frozen["script_sha256"] == freeze["source"]["files"]["scripts/check_gaussian_refit_monte_carlo.R"] and
            actual["source_mc_sha256"] == frozen_report_sha256 and actual["runtime_script_sha256"] == runtime_script_sha256,
            "Monte Carlo computation source or frozen-report link differs")
    keys = {(scale, method, h) for scale in ("log1p_cms", "raw_cms")
            for method in ("production_quantile_grid", "empirical_distribution", "seven_quantile_grid") for h in (8, 28)}
    def summary(rows, draws, seed):
        result = {(r["score_scale"], r["method"], int(r["horizon_days"])): r for r in rows}
        require(len(rows) == 12 and set(result) == keys and all(
                r["n_draws"] == draws and r["seed"] == seed and
                isinstance(r["mean_crps"], (int, float)) and math.isfinite(r["mean_crps"]) and r["mean_crps"] >= 0
                for r in rows), "Monte Carlo score summaries are incomplete or use different seeds/draw counts")
        return result
    def comparison(rows, a, b, na, nb, stable):
        lookup = {(r["score_scale"], r["method"], int(r["horizon_days"])): r for r in rows}
        require(len(rows) == 12 and set(lookup) == keys, "Incomplete Monte Carlo comparison cells")
        for k, row in lookup.items():
            x, y = a[k]["mean_crps"], b[k]["mean_crps"]
            delta, relative = abs(y-x), abs(y-x)/max(abs(y), 1e-12)
            require(row["smaller_draws"] == na and row["larger_draws"] == nb and all(
                    math.isclose(row[field], value, rel_tol=1e-10, abs_tol=1e-12)
                    for field, value in (("mean_crps_smaller", x), ("mean_crps_larger", y),
                                         ("absolute_difference", delta), ("relative_difference", relative))),
                    "Monte Carlo comparison disagrees with its score summaries")
            require(not stable or k[1] == "seven_quantile_grid" or relative <= .01,
                    "Monte Carlo primary-score stability exceeds one percent")
    for rid in sorted(expected):
        f, a, accepted, prediction = frozen["cases"][rid], actual["cases"][rid], acceptances[rid], predictions[rid]
        require(f.get("computation_completed") is True and f.get("primary_change_at_most_one_percent") is True and
                a.get("completed") is True and a.get("exact_regeneration_identical") is True and
                a.get("actual_primary_change_at_most_one_percent") is True, "Monte Carlo stability or exact replay failed: " + rid)
        require(f["fit_sha256"] == a["fit_sha256"] == accepted["fit_sha256"] and
                Path(f["fit_path"]) == Path(accepted["fit_path"]) and
                a["actual_cache_sha256"] == prediction["prediction_sha256"] and
                Path(a["actual_cache_path"]) == Path(prediction["prediction_path"]) and
                a["actual_seed"] == prediction["seed"] and f["verification_dates"] == prediction["target_dates"] and
                f["family"] == prediction["family"] and f["cutoff"] == prediction["cutoff"],
                "Monte Carlo fit/cache/seed/target identity differs: " + rid)
        sample_rows = {}
        for name, draws, seed in (("base", 4096, 777), ("larger", 8192, 12345), ("largest", 16384, 24691)):
            if name not in f["samples"]:
                require(name == "largest", "Required independent Monte Carlo sample is absent")
                continue
            sample = f["samples"][name]
            control = sample["forecast_draw_control"]
            require(sample["n_draws"] == draws and sample["seed"] == seed and
                    control["requested"] == control["actual"] == draws and control["seed"] == seed and
                    control["resample"] is True and control["cache_used"] is False and
                    sample["predictive_method"] == prediction["predictive_method"] and
                    0 <= sample["independent_identity_max_relative_error"] <= 1e-12,
                    "Independent Monte Carlo draw metadata differs: " + rid)
            sample_rows[name] = summary(sample["summary"], draws, seed)
        has_largest = "largest" in sample_rows
        require(f["escalated_to_16384"] is has_largest, "Monte Carlo escalation metadata disagrees")
        comparison(f["comparisons"]["4096_vs_8192"], sample_rows["base"], sample_rows["larger"], 4096, 8192, not has_largest)
        if has_largest:
            comparison(f["comparisons"]["8192_vs_16384"], sample_rows["larger"], sample_rows["largest"], 8192, 16384, True)
        current = summary(a["actual_summary"], prediction["draws"], prediction["seed"])
        actual_largest = "actual4096_vs_16384" in a["comparisons"]
        comparison(a["comparisons"]["actual4096_vs_8192"], current, sample_rows["larger"], 4096, 8192, not actual_largest)
        if actual_largest:
            larger = sample_rows.get("largest")
            if larger is None:
                extra = a["additional_samples"]
                require(extra["n_draws"] == 16384 and extra["seed"] == 24691, "Actual-cache escalation seed/draw count differs")
                larger = summary(extra["summary"], 16384, 24691)
            comparison(a["comparisons"]["actual4096_vs_16384"], current, larger, 4096, 16384, True)
        accepted_score = accepted["score_summary"]
        accepted_score = accepted_score if isinstance(accepted_score, list) else [accepted_score]
        scored = [r for r in accepted_score if int(r["horizon_days"]) == 28]
        require(len(scored) == 1 and math.isclose(scored[0]["mean_crps"], current["log1p_cms", "production_quantile_grid", 28]["mean_crps"], rel_tol=1e-11, abs_tol=1e-12),
                "Actual-cache Monte Carlo score differs from accepted production score: " + rid)
    return dict(passed=True, verified_cases=15, all_primary_stability_checks_passed=True,
                exact_actual_cache_regeneration=True, descriptive_near_ties=frozen.get("descriptive_near_ties", []))


def monte_carlo_sources(campaign, run_ids):
    directory = campaign / "control/mc"
    plan = json.loads((campaign / "control/campaign.json").read_text())
    freeze = json.loads((campaign / "control/source_freeze.json").read_text())
    paths = {"followup": directory / "followup_status.json", "frozen": directory / "all_accepted.json",
             "actual": directory / "all_accepted.actual_cache.json", "actual_script": directory / "check_actual_cache_monte_carlo.R",
             "frozen_script": Path(plan["repo_root"]) / "scripts/check_gaussian_refit_monte_carlo.R",
             "truth": Path(plan["verification_truth"]["copied_path"])}
    reports = {k: json.loads(paths[k].read_text()) for k in ("followup", "frozen", "actual")}
    require(set(run_ids) == {r["run_id"] for r in plan["cases"]}, "Monte Carlo cases differ from import candidates")
    acceptances = {rid: json.loads((campaign / "control/acceptance" / (rid + ".json")).read_text()) for rid in run_ids}
    predictions = {rid: json.loads((campaign / "control/predictions" / (rid + ".json")).read_text()) for rid in run_ids}
    require(sha(paths["frozen_script"]) == freeze["source"]["files"]["scripts/check_gaussian_refit_monte_carlo.R"] and
            sha(paths["truth"]) == plan["verification_truth"]["copied_sha256"], "Monte Carlo script or verification truth changed")
    acceptance = monte_carlo_acceptance(plan, freeze, reports["followup"], reports["frozen"], reports["actual"],
                                        acceptances, predictions, sha(paths["frozen"]), sha(paths["actual_script"]))
    return paths, acceptance


def portable_distributions(campaign, run_ids):
    """Verify the separately exported, freshly regenerated forecast distributions."""
    directory = campaign / "control/portable_forecasts"
    status = json.loads((directory / "status.json").read_text())
    expected = set(run_ids)
    require(len(expected) == 15 and status.get("state") == "complete" and
            status.get("accepted") == status.get("exported_verified") == 15 and
            status.get("historical_arrays_included") is False and
            status.get("all_exact_regeneration_without_full_fit") is True,
            "Fifteen verified portable forecast distributions are required")
    rows = status["cases"]
    require(len(rows) == 15 and {r["run_id"] for r in rows} == expected,
            "Portable forecast export cases differ from the accepted campaign")
    result = {}
    for record in rows:
        rid = record["run_id"]
        path, metadata_path = directory / (rid + ".rds"), directory / (rid + ".json")
        require(Path(record["portable_path"]).resolve() == path.resolve() and
                Path(record["metadata_path"]).resolve() == metadata_path.resolve() and
                sha(metadata_path) == record["metadata_sha256"], "Portable metadata identity changed: " + rid)
        metadata = json.loads(metadata_path.read_text())
        acceptance = json.loads((campaign / "control/acceptance" / (rid + ".json")).read_text())
        prediction = json.loads((campaign / "control/predictions" / (rid + ".json")).read_text())
        require(metadata.get("verification_status") == "passed" and
                metadata.get("exact_production_cache_regeneration_identical") is True and
                metadata.get("full_fit_loaded_for_regeneration") is False and
                metadata.get("historical_arrays_included") is False,
                "Portable distribution has not passed independent regeneration: " + rid)
        require(metadata["run_id"] == rid and metadata["family"] == prediction["family"] and
                metadata["cutoff"] == prediction["cutoff"] and metadata["internal_scale"] == "log1p_cms" and
                metadata["sample_dependence"] == "marginal_per_lead" and
                metadata["prediction_method"] == prediction["predictive_method"] and
                metadata["forecast_dates"] == prediction["target_dates"] and
                metadata["production_draws"] == prediction["draws"] and
                metadata["production_seed"] == prediction["seed"], "Portable forecast identity differs: " + rid)
        require(Path(metadata["portable_path"]).resolve() == path.resolve() and
                metadata["portable_sha256"] == record["portable_sha256"] == sha(path) and
                path.stat().st_size == metadata["portable_bytes"] == record["portable_bytes"],
                "Portable distribution hash or size differs: " + rid)
        require(metadata["source_fit_sha256"] == acceptance["fit_sha256"] and
                Path(metadata["source_fit_path"]).resolve() == Path(acceptance["fit_path"]).resolve() and
                metadata["actual_cache_sha256"] == prediction["prediction_sha256"] and
                Path(metadata["actual_cache_path"]).resolve() == Path(prediction["prediction_path"]).resolve(),
                "Portable forecast source differs from the accepted fit/cache: " + rid)
        result[rid] = dict(portable_path=str(path), portable_sha256=sha(path),
                           portable_metadata_path=str(metadata_path), portable_metadata_sha256=sha(metadata_path))
    return result


def discover(campaign):
    result = []
    plan_path = campaign / "control/campaign.json"
    plan = json.loads(plan_path.read_text()) if plan_path.is_file() else None
    require(plan is not None, "An explicit source-frozen campaign plan is required")
    planned = {r["run_id"]: r for r in plan["cases"]} if plan else {}
    if plan:
        control = campaign / "control"
        frozen = json.loads((control / "source_freeze.json").read_text())
        require(sha(plan_path) == frozen["campaign_sha256"], "Campaign changed after source freeze")
        equivalence_path = Path(frozen["input_equivalence_gate"])
        equivalence = json.loads(equivalence_path.read_text())
        require(equivalence.get("passed") is True and sha(equivalence_path) == frozen["input_equivalence_sha256"], "Unverified common-input equivalence")
        require(set(equivalence["cutoffs"]) == set(CUTOFFS) and all(set(v["comparisons"]) == set(FAMILIES) for v in equivalence["cutoffs"].values()), "Incomplete input-equivalence cases")
        preflight_path = Path(frozen["config_preflight_path"])
        require(sha(preflight_path) == frozen["config_preflight_sha256"] and json.loads(preflight_path.read_text()).get("passed") is True, "Unverified configuration/verification-truth preflight")
        state = json.loads((control / "status.json").read_text())
        require(state.get("state") == "complete" and state.get("accepted") == 15 and all(state["cases"].get(rid, {}).get("status") == "accepted" for rid in planned), "Campaign has not completed all fifteen accepted fits")
    portable = portable_distributions(campaign, planned)
    monte_carlo_sources(campaign, planned)
    for path in sorted((campaign / "runs").glob("*/run_manifest.yaml")):
        run = path.parent
        planned_row = planned.get(run.name, {})
        family = planned_row.get("family") or next((f for f in FAMILIES if run.name.endswith("_" + f)), None)
        if family is None:
            continue
        cfg = load_yaml(run / "resolved_config.yaml")
        require(cfg["run"]["run_id"] == run.name and cfg["dates"]["data_start"] == "1987-05-29", "Run identity or full-history start differs: " + run.name)
        cutoff = str(planned_row.get("cutoff") or cfg.get("dates", {}).get("cutoff_date", cfg.get("dates", {}).get("cutoff", ""))).replace("-", "")
        if cutoff not in CUTOFFS:
            cutoff = next((c for c in CUTOFFS if "_" + c + "_" in run.name), "")
        require(cutoff in CUTOFFS, "Unrecognized cutoff: " + run.name)
        manifest = load_yaml(path)
        require(all(manifest.get("stages", {}).get(s, {}).get("status") == "pass" for s in ("data_prep_shared", "fit", "post", "validate", "report")),
                "Incomplete campaign row: " + run.name)
        prediction = run / "post/cache/y_reps_ndlm_log1p.rds"
        score = run / "post/outputs" / run.name / "tables/crps_forecast_per_time.csv"
        require(prediction.is_file() and score.is_file(), "Missing corrected predictions or scores: " + run.name)
        origin = date(int(cutoff[:4]), int(cutoff[4:6]), int(cutoff[6:]))
        extra = {}
        if plan:
            acceptance_path = campaign / "control/acceptance" / (run.name + ".json")
            metadata_path = campaign / "control/predictions" / (run.name + ".json")
            acceptance = json.loads(acceptance_path.read_text())
            metadata = json.loads(metadata_path.read_text())
            require(acceptance.get("passed") is True and acceptance.get("numerical_complete") is True and acceptance.get("input_equivalence_verified") is True and all(acceptance["checks"].values()), "Gaussian numerical acceptance failed: " + run.name)
            accepted_factor_residual(acceptance, family)
            require(acceptance["effective_start"] == "1987-05-29" and acceptance["effective_end"] == origin.isoformat() and acceptance["expected_T"] == equivalence["cutoffs"][cutoff]["historical_rows"], "Accepted historical window differs: " + run.name)
            require(metadata.get("status") == "passed" and metadata.get("internal_scale") == "log1p_cms" and metadata["source_commit"] == frozen["source"]["commit"], "Unverified corrected prediction units/source: " + run.name)
            require(metadata["family"] == family and metadata["cutoff"] == cutoff and metadata["run_id"] == run.name and metadata["config_sha256"] == planned_row["config_sha256"], "Prediction/configuration identity mismatch: " + run.name)
            require(sha(planned_row["config_path"]) == planned_row["config_sha256"], "Source configuration changed after fitting: " + run.name)
            require(metadata["prediction_sha256"] == sha(prediction) and Path(metadata["prediction_path"]).resolve() == prediction.resolve(), "Prediction hash/path mismatch: " + run.name)
            require(metadata["horizon_days"] == 28 and metadata["target_dates"] == [(origin + timedelta(days=k)).isoformat() for k in range(1,29)], "Prediction target dates differ: " + run.name)
            require(metadata["sample_dependence"] == "marginal_per_lead" and metadata["predictive_method"] == ("integrated_student_t" if family == "ndlm_univar_keep" else "gaussian_variational_scale_mixture"), "Unexpected corrected predictive distribution: " + run.name)
            extra = dict(acceptance_path=str(acceptance_path), acceptance_sha256=sha(acceptance_path),
                         prediction_metadata_path=str(metadata_path), prediction_metadata_sha256=sha(metadata_path),
                         predictive_method=metadata["predictive_method"], source_commit=metadata["source_commit"],
                         expected_draws=metadata["draws"], source_config_path=planned_row["config_path"], source_config_sha256=metadata["config_sha256"],
                         **portable[run.name])
        result.append(dict(cutoff=cutoff, origin_date=origin.isoformat(),
                           model_id=FAMILIES[family], family=family, run_id=run.name, run_root=str(run),
                           prediction_path=str(prediction), score_path=str(score),
                           prediction_sha256=sha(prediction), config_sha256=sha(run / "resolved_config.yaml"),
                           score_sha256=sha(score), run_manifest_sha256=sha(path), **extra))
    require(len(result) == 15 and {(r["cutoff"], r["family"]) for r in result} == {(c, f) for c in CUTOFFS for f in FAMILIES},
            "A complete campaign requires exactly five cutoffs times three Gaussian variants")
    return sorted(result, key=lambda r: (r["cutoff"], r["model_id"]))


def prepare_bundle(root, stage, sources):
    old = root / "artifacts/no_refit_revision"
    frozen = stage / "frozen"
    shutil.copytree(old / "inputs", frozen / "inputs")
    shutil.copytree(old / "reproduce", frozen / "reproduce")
    for p in frozen.rglob("*"):
        if p.is_file():
            p.chmod(0o644)
    dims = {(r["cutoff"], r["model_id"]): r for r in read(stage / "export/gaussian_prediction_dimensions.csv")}
    registry = read(frozen / "inputs/representations.csv")
    lookup = {(r["cutoff"], r["model_id"]): r for r in sources}
    for k, s in lookup.items():
        if "expected_draws" in s:
            require(int(dims[k]["n_values_nominal"]) == int(s["expected_draws"]), "Stored prediction count differs from accepted metadata")
    for r in registry:
        k = (r["origin_date"].replace("-", ""), r["model_id"])
        if k not in lookup:
            continue
        s = lookup[k]; dest = frozen / r["input_snapshot_relpath"]
        shutil.copyfile(s["prediction_path"], dest)
        r.update(source_run_id=s["run_id"], original_source_path=s["prediction_path"], source_sha256=sha(dest),
                 n_values_nominal=dims[k]["n_values_nominal"], n_random_draws=dims[k]["n_values_nominal"],
                 generator_evidence_id="corrected_gaussian_refit_20261205")
    write(frozen / "inputs/representations.csv", registry)
    daily = read(frozen / "inputs/legacy_scores.csv")
    newdaily = {key(r): r for r in read(stage / "export/gaussian_daily_scores.csv")}
    require(len(newdaily) == 420, "Expected 420 corrected Gaussian forecast cases")
    for r in daily:
        if r["model"] not in GAUSSIAN:
            continue
        s = newdaily[key(r)]
        # Cross-check the campaign's post score independently against stored values.
        source = lookup[key(r)[:2]]
        post = [v for v in read(source["score_path"]) if int(v["lead_day"]) == int(r["lead_day"]) and
                v.get("model_variant", source["family"]) == source["family"]]
        require(len(post) == 1 and math.isclose(float(post[0]["crps"]), float(s["crps"]), rel_tol=1e-11, abs_tol=1e-12),
                "Stored prediction and production score disagree: " + repr(key(r)))
        r.update(s)
    write(frozen / "inputs/legacy_scores.csv", daily)
    m = json.loads((frozen / "inputs/manifest.json").read_text())
    for entry in m["files"]:
        p = frozen / entry["input_snapshot_relpath"]
        entry.update(sha256=sha(p), bytes=p.stat().st_size)
    m["gaussian_refit_sources"] = sources
    m["historical_bundle_role"] = "Non-Gaussian predictions and pure scoring source remain frozen; Gaussian predictions are replaced."
    dump(frozen / "inputs/manifest.json", m)
    command(["Rscript", "--vanilla", frozen / "reproduce/scripts/build_no_refit_review_diagnostics.R",
             "--inputs-manifest", frozen / "inputs/manifest.json", "--output-dir", stage / "diagnostics"], root)
    # The pure replay uses the same computation for all 70 representations.
    # Retain old non-Gaussian cells exactly, including their archived precision.
    for p in (stage / "diagnostics/results").glob("*.csv"):
        prior = old / "results" / p.name
        if prior.is_file():
            original, corrected = read(prior), read(p)
            preserved(original, corrected, p.name)
    shutil.copytree(frozen / "inputs", stage / "diagnostics/inputs")
    # Only one portable copy of the input/source bundle is retained.
    shutil.rmtree(frozen)
    return daily, dims


def comparison_tables(root, stage, daily):
    base = root / "artifacts/comment2_revision/external_baselines"
    original = read(base / "per_time.csv")
    preserved(original, daily, "daily distribution scores")
    write(stage / "comparisons/per_time.csv", daily)
    data = {key(r): r for r in daily}
    origins = read(base / "by_origin_horizon.csv")
    for r in origins:
        if r["model"] in GAUSSIAN:
            c, h = r["cutoff_date"].replace("-", ""), int(r["horizon_days"])
            score = math.fsum(float(data[c, r["model"], k]["crps"]) for k in range(1, h + 1)) / h
            ref = float(r["mean_climatology_crps"])
            r.update(mean_crps=format(score, ".17g"), crpss=format(1 - score / ref, ".17g"))
    preserved(read(base / "by_origin_horizon.csv"), origins, "origin summaries")
    write(stage / "comparisons/by_origin_horizon.csv", origins)
    aggregate = read(base / "aggregate.csv")
    for r in aggregate:
        if r["model"] in GAUSSIAN:
            score = math.fsum(float(v["mean_crps"]) for v in origins if v["model"] == r["model"] and v["horizon_days"] == r["horizon_days"]) / 5
            r.update(mean_crps=format(score, ".17g"), crpss=format(1 - score / float(r["mean_climatology_crps"]), ".17g"))
    preserved(read(base / "aggregate.csv"), aggregate, "aggregate summaries")
    write(stage / "comparisons/aggregate.csv", aggregate)
    return origins, aggregate


def authority_rows(root, stage, sources, origins):
    rows = read(root / "artifacts/he2_publication_freeze/he2_bayesian_publication_manifest.csv")
    look = {(r["cutoff"], r["model_id"]): r for r in sources}
    for r in rows:
        if r["manuscript_label"] not in GAUSSIAN:
            continue
        s = look[r["cutoff"], r["manuscript_label"]]
        score = next(v for v in origins if v["cutoff_date"].replace("-", "") == r["cutoff"] and v["model"] == r["manuscript_label"] and v["horizon_days"] == "28")
        old_run = r["run_id"]
        for field in ("run_id", "artifact_run_id"):
            r[field] = s["run_id"]
        for field in ("run_root", "artifact_run_root"):
            r[field] = s["run_root"]
        for field in ("resolved_config_path", "artifact_resolved_config_path"):
            r[field] = str(Path(s["run_root"]) / "resolved_config.yaml")
        cfg = load_yaml(Path(s["run_root"]) / "resolved_config.yaml")
        model_cfg = cfg["models"]["ndlm_univar" if s["family"] == "ndlm_univar_keep" else "ndlm_main"]
        r["implementation_mode"] = model_cfg["implementation_mode"]
        for column, name in (("state_evolution_json", "state_evolution"), ("prior_json", "prior"), ("seasonality_json", "seasonality")):
            r[column] = json.dumps(model_cfg.get(name, {}), sort_keys=True, separators=(",", ":"))
        r.update(compare_dir="", reused_external_pass="False", campaign_lineage="gaussian_correctness_refit_20261205:full_history",
                 replaced_source_run_id=old_run, replacement_reason="verified_gaussian_implementation_corrections",
                 publication_note="Full-history corrected Gaussian fit on matching per-origin article inputs.",
                 crps_exact=score["mean_crps"], crps_display4=format(float(score["mean_crps"]), ".4f"),
                 score_source=s["score_path"])
    preserved(read(root / "artifacts/he2_publication_freeze/he2_bayesian_publication_manifest.csv"), rows, "45-row publication authority")
    write(stage / "publication_manifest.csv", rows)


def revised_claims(root, origins, dims):
    """Derive Gaussian-dependent comparisons from the same table inputs."""
    import re
    text = (root / "wileyNJD-APA.tex").read_text()
    lookup = {(r["cutoff_date"].replace("-", ""), r["model"], int(r["horizon_days"])): float(r["mean_crps"]) for r in origins}
    candidates = tuple(FAMILIES.values()) + ("AL-U-T1", "AL-M-T0", "AL-M-T1", "exAL-U-T1", "exAL-M-T0", "exAL-M-T1", "RAW-GLOFAS", "RAW-NWS")
    bayesian_candidates = tuple(m for m in candidates if not m.startswith("RAW-"))
    months = dict(zip(CUTOFFS, ("January 2021", "November 2021", "December 2021", "May 2022", "December 2022")))
    def origins_text(n):
        return ("all five origins" if n == 5 else ("none of the five origins" if n == 0 else ("one", "two", "three", "four")[n-1] + " of the five origins"))
    def joined(values):
        return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " and " + values[-1]
    def wins(method, h, candidate_set=candidates):
        return sum(lookup[c, method, h] <= min(lookup[c, m, h] for m in candidate_set if (c,m,h) in lookup) for c in CUTOFFS)
    n28, n8 = (sum(lookup[c,"N-M-T1",h] < lookup[c,"N-M-T0",h] for c in CUTOFFS) for h in (28,8))
    pooled_eight = {m: math.fsum(lookup[c,m,8] for c in CUTOFFS) / len(CUTOFFS)
                   for m in sorted({r["model"] for r in origins}) if all((c,m,8) in lookup for c in CUTOFFS)}
    pooled_minimum = min(pooled_eight.values())
    pooled_winners = [m for m,v in pooled_eight.items() if v == pooled_minimum]
    pooled_names = joined([m.replace("RAW-NWS", "raw NWS").replace("RAW-GLOFAS", "raw GloFAS") for m in pooled_winners])
    pooled_sentence = f"Over eight days, {pooled_names} {'has' if len(pooled_winners) == 1 else 'have'} the lowest pooled transformed-scale CRPS, {pooled_minimum:.5f}"
    pooled_sentence += (f" versus {pooled_eight['exAL-M-T1']:.5f} for exAL-M-T1." if "exAL-M-T1" not in pooled_winners else ".")
    anchor = "EMOS-GLOFAS also improves on climatology,"
    require(text.count(anchor) == 1, "The pooled forecast-comparison paragraph needs manual reconciliation")
    text = text.replace(anchor, pooled_sentence + " " + anchor)
    groups = {}
    for c in CUTOFFS:
        best = min(lookup[c,m,8] for m in candidates)
        for m in candidates:
            if lookup[c,m,8] == best:
                groups.setdefault(m, []).append(months[c])
    eight = "; ".join(m.replace("RAW-NWS", "raw NWS").replace("RAW-GLOFAS", "raw GloFAS") + " in " + joined(v) for m,v in groups.items())
    paragraph = ("Within AL and exAL, source inclusion and retention of forecast transfer improve 28-day CRPS at every origin. "
        f"The exAL-M-T1 model has the lowest score among the nine Bayesian variants and raw products at {origins_text(wins('exAL-M-T1',28))} over 28 days. "
        f"For the Gaussian likelihood, N-M-T1 improves on N-M-T0 at {origins_text(n28)} over 28 days and {origins_text(n8)} over eight days. "
        f"Eight-day minima among the Bayesian variants and raw products occur for {eight}. "
        "Source inclusion improves exAL at four origins and AL at three over eight days; exAL-M-T1 improves on AL-M-T1 at four.")
    text, n = re.subn(r"^Within AL and exAL,.*$", lambda _: paragraph, text, flags=re.MULTILINE)
    require(n == 1, "The scientific comparison paragraph needs manual reconciliation")
    text = text.replace("Exact empirical-distribution scores retain the principal aggregate transformed-scale ordering", "Exact empirical-distribution scores provide a complementary comparison on the same predictive values")
    text = text.replace("The independent-draw adjustment is small for 2,000-draw syntheses and larger for smaller Gaussian and raw ensembles.",
                        "The independent-draw adjustment depends on representation size and predictive dispersion.")
    text = text.replace("Large discharge-scale scores for N-M-T1 and exAL-M-T0 reveal extreme-tail sensitivity.",
                        "Discharge-scale scores also reflect the influence of predictive tail values.")
    text = text.replace("It outperforms the other Bayesian variants at every origin and EMOS at four of five origins;",
                        f"It has the lowest 28-day CRPS among the nine Bayesian variants at {origins_text(wins('exAL-M-T1',28,bayesian_candidates))} and improves on EMOS at four;" )
    text = text.replace("its aggregate 28-day advantage also persists on the discharge scale.",
                        "its aggregate 28-day advantage over raw GloFAS and EMOS also persists on the discharge scale.")
    raw_nws_better = [months[c] for c in CUTOFFS if lookup[c,"RAW-NWS",8] < lookup[c,"exAL-M-T1",8]]
    nws_comparison = ("raw NWS improves on exAL-M-T1 over eight days in " + joined(raw_nws_better)) if raw_nws_better else "exAL-M-T1 improves on raw NWS over eight days at every origin"
    text = text.replace("EMOS performs better in May 2022 over both horizons, whereas raw NWS leads at the two winter eight-day origins.",
                        "EMOS improves on exAL-M-T1 in May 2022 over both horizons, whereas " + nws_comparison + ".")
    counts = {m: sorted({int(v["n_values_nominal"]) for (c,mm),v in dims.items() if mm == m}) for m in GAUSSIAN}
    def count_text(m):
        v = counts[m]
        return f"{v[0]:,}" if len(v) == 1 else f"{min(v):,}--{max(v):,}"
    replacement = ", ".join(m + " " + count_text(m) for m in ("N-U-T1", "N-M-T0", "N-M-T1"))
    text, n = re.subn(r"Gaussian U models 64, Gaussian M models 48", lambda _: replacement, text)
    require(n == 1, "The Gaussian draw-count sentence needs manual reconciliation")
    text = text.replace("The AL and exAL fits use mean-field VB; Gaussian variants use Gaussian filtering and smoothing.",
        "The AL and exAL fits use mean-field VB. The Gaussian univariate model uses conjugate normal--inverse-gamma filtering and Student-$t$ observation prediction; the multivariate Gaussian variants alternate Gaussian state filtering and smoothing with variational variance updates.")
    text = text.replace("The approximation separates the joint Gaussian state trajectory,",
                        "For the AL and exAL models, the approximation separates the joint Gaussian state trajectory,")
    definition = "U denotes gauge-only observations and M includes external-product channels: univariate and multivariate refer to information sources, while every model predicts one gauge."
    require(text.count(definition) == 1, "The historical observation-source definition needs manual reconciliation")
    text = text.replace(definition,
        "U denotes gauge-only historical observations and M also includes retrospective-product channels: univariate and multivariate refer to historical information sources, while every model predicts one gauge. U forecasts propagate the gauge state using the supplied covariate paths; M forecasts also condition on available product members.")
    appendix = (root / "appendices.tex").read_text().replace(
        "AL and exAL fits use mean-field variational Bayes (VB); Gaussian variants use Gaussian filtering and smoothing.",
        "AL and exAL fits use mean-field variational Bayes (VB). Gaussian U-T1 uses conjugate normal--inverse-gamma filtering and Student-$t$ prediction; Gaussian multivariate variants use Gaussian state recursions within VB variance updates.")
    appendix = appendix.replace("with gauge-only (U) or source-inclusive (M) observations",
                                "with gauge-only (U) or source-inclusive (M) historical observations")
    evidence = dict(exAL_M_T1_28day_minimum_origins=wins("exAL-M-T1",28),
                    pooled_eight_day_minimum_methods=pooled_winners, pooled_eight_day_mean_crps=pooled_eight,
                    exAL_M_T1_28day_bayesian_minimum_origins=wins("exAL-M-T1",28,bayesian_candidates),
                    raw_nws_8day_improvement_over_exAL_M_T1_origins=raw_nws_better, gaussian_transfer_28day_improvement_origins=n28,
                    gaussian_transfer_8day_improvement_origins=n8, eight_day_minimum_methods=groups, draw_counts=counts)
    return text, appendix, evidence


def revised_package(root):
    package = json.loads((root / "PUBLICATION_PACKAGE.json").read_text())
    redirects = {
        "main_aggregate": "comparisons/aggregate.csv",
        "main_calibration": "diagnostics/results/interval_summary.csv",
        "si_origin_crps": "comparisons/by_origin_horizon.csv",
        "si_exact_score_sensitivity": "diagnostics/results/summary_pooled.csv",
        "si_discharge_score": "diagnostics/results/summary_pooled.csv",
        "si_origin_coverage": "diagnostics/results/interval_summary.csv",
    }
    for asset in package["submitted_assets"]:
        if asset["id"] in redirects:
            asset["sources"] = [str(BASE / redirects[asset["id"]])]
    package.setdefault("additional_retained_evidence", []).append({
        "id": "gaussian_full_history_authority", "path": str(BASE / "publication_manifest.csv"),
        "disposition": "repository", "note": "Current 45-row authority with fifteen corrected Gaussian fits; previous scientific bundles are retained as historical evidence."})
    return package


def import_campaign(root, campaign):
    require(not (root / BASE).exists(), "This article already has a Gaussian replacement bundle; use --check or a new worktree")
    sources = discover(campaign)
    mc_paths, mc_acceptance = monte_carlo_sources(campaign, [s["run_id"] for s in sources])
    figure_hashes = {a["path"]: sha(root / a["path"]) for a in json.loads((root / "PUBLICATION_PACKAGE.json").read_text())["submitted_assets"] if a["kind"] == "figure"}
    # All imports are built away from active article paths until validation ends.
    with tempfile.TemporaryDirectory(prefix="gaussian-article-", dir=root / "artifacts") as tmp:
        stage = Path(tmp)
        write(stage / "sources.csv", sources)
        mc_files = {}
        for name, source in mc_paths.items():
            folder = "reproduce/monte_carlo" if name.endswith("script") else "workflow_acceptance/monte_carlo"
            target = stage / folder / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            mc_files[name] = dict(source_path=str(source), snapshot_relpath=str(target.relative_to(stage)), sha256=sha(target))
        dump(stage / "workflow_acceptance/monte_carlo/source_files.json", mc_files)
        dump(stage / "workflow_acceptance/monte_carlo/acceptance.json", mc_acceptance)
        for name in ("campaign.json", "source_freeze.json", "input_equivalence.json", "config_preflight.json", "status.json"):
            source = campaign / "control" / name
            target = stage / "workflow_acceptance" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for s in sources:
            for field in ("acceptance_path", "prediction_metadata_path"):
                source = Path(s[field])
                target = stage / "workflow_acceptance" / source.parent.name / source.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            for field in ("portable_path", "portable_metadata_path"):
                source = Path(s[field])
                target = stage / "forecast_distributions" / source.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        portable_directory = campaign / "control/portable_forecasts"
        shutil.copyfile(portable_directory / "status.json", stage / "workflow_acceptance/portable_forecasts_status.json")
        plan = json.loads((campaign / "control/campaign.json").read_text())
        freeze = json.loads((campaign / "control/source_freeze.json").read_text())
        helper = Path(plan["repo_root"]) / "R/environmetrics/02_helpers_core.R"
        require(sha(helper) == freeze["source"]["files"]["R/environmetrics/02_helpers_core.R"],
                "Frozen portable forecasting helper changed")
        require(all(json.loads(Path(s["portable_metadata_path"]).read_text())["core_helper_sha256"] == sha(helper) for s in sources),
                "Portable regeneration used a different prediction helper")
        replay = stage / "reproduce/forecast_distributions"
        replay.mkdir(parents=True)
        shutil.copyfile(helper, replay / "02_helpers_core.R")
        for name in ("export_distribution.R", "verify_distribution.R"):
            source = portable_directory / name
            expected = "export_script_sha256" if name.startswith("export") else "verification_script_sha256"
            require(all(json.loads(Path(s["portable_metadata_path"]).read_text())[expected] == sha(source) for s in sources),
                    "Portable export/verification source changed: " + name)
            shutil.copyfile(source, replay / name)
        command(["Rscript", "--vanilla", root / "scripts/export_gaussian_refit_predictions.R", root,
                 stage / "sources.csv", stage / "export"], root)
        daily, dims = prepare_bundle(root, stage, sources)
        origins, aggregate = comparison_tables(root, stage, daily)
        authority_rows(root, stage, sources, origins)
        for name in ("promote_gaussian_refits.py", "export_gaussian_refit_predictions.R", "verify_gaussian_portable_forecasts.R", "compact_publication.py"):
            target = stage / "reproduce/article" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / "scripts" / name, target)
        command(["Rscript", "--vanilla", root / "scripts/verify_gaussian_portable_forecasts.R", stage,
                 stage / "workflow_acceptance/portable_regeneration.json"], root)
        main, appendix, claims = revised_claims(root, origins, dims)
        dump(stage / "claims.json", claims)
        (stage / "previous_wileyNJD-APA.tex").write_bytes((root / "wileyNJD-APA.tex").read_bytes())
        (stage / "previous_appendices.tex").write_bytes((root / "appendices.tex").read_bytes())
        (stage / "revised_wileyNJD-APA.tex").write_text(main)
        (stage / "revised_appendices.tex").write_text(appendix)
        (stage / "previous_PUBLICATION_PACKAGE.json").write_bytes((root / "PUBLICATION_PACKAGE.json").read_bytes())
        dump(stage / "revised_PUBLICATION_PACKAGE.json", revised_package(root))
        for s in sources:
            for path_field, hash_field in (("prediction_path", "prediction_sha256"), ("acceptance_path", "acceptance_sha256"),
                                          ("prediction_metadata_path", "prediction_metadata_sha256"),
                                          ("portable_path", "portable_sha256"), ("portable_metadata_path", "portable_metadata_sha256"),
                                          ("score_path", "score_sha256"), ("source_config_path", "source_config_sha256")):
                require(sha(s[path_field]) == s[hash_field], "Accepted campaign source changed during import: " + s[path_field])
        dump(stage / "source_manifest.json", {"schema": 1, "campaign_root": str(campaign), "sources": sources,
             "monte_carlo": dict(acceptance=mc_acceptance, files=mc_files),
             "draw_counts": [{"cutoff": c, "model_id": m, "n_values_nominal": int(v["n_values_nominal"])} for (c,m),v in sorted(dims.items())],
             "historical_article_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
             "preserved_non_gaussian_rows": True, "submitted_figure_sha256": figure_hashes,
             "source_predictions_unchanged": all(sha(s["prediction_path"]) == s["prediction_sha256"] for s in sources)})
        for item in mc_files.values():
            require(sha(item["source_path"]) == item["sha256"], "Monte Carlo source changed during import")
        inventory = {str(p.relative_to(stage)): sha(p) for p in stage.rglob("*") if p.is_file()}
        dump(stage / "manifest.json", {"schema": 1, "status": "validated", "files": inventory})
        shutil.copytree(stage, root / BASE)
    redirects = {name: str(BASE / rel) for name, rel in REDIRECTS.items()}
    active = {"schema": 1, "kind": "gaussian_correctness_refit", "bundle": str(BASE), "manifest_sha256": sha(root / BASE / "manifest.json"),
              "publication_manifest": str(BASE / "publication_manifest.csv"), "compact_inputs": redirects,
              "draw_counts": json.loads((root / BASE / "source_manifest.json").read_text())["draw_counts"]}
    old_manifest = json.loads((root / "artifacts/compact_publication/manifest.json").read_text())
    paths = {ACTIVE, Path("wileyNJD-APA.tex"), Path("appendices.tex"), Path("PUBLICATION_PACKAGE.json"),
             Path("artifacts/compact_publication/manifest.json"), *(Path(p) for p in old_manifest["outputs"])}
    before = {p: (root / p).read_bytes() if (root / p).is_file() else None for p in paths}
    try:
        dump(root / ACTIVE, active)
        for name in ("wileyNJD-APA.tex", "appendices.tex", "PUBLICATION_PACKAGE.json"):
            (root / name).write_bytes((root / BASE / ("revised_" + name)).read_bytes())
        command([sys.executable, "scripts/compact_publication.py", "--root", root, "--refresh-sources"], root)
        check(root)
    except BaseException:
        # Restore every previously active article byte. Keep failed derived
        # evidence in the ignored review tree; model fits are never touched.
        for path, content in before.items():
            if content is None:
                (root / path).unlink(missing_ok=True)
            else:
                (root / path).write_bytes(content)
        (root / "reports").mkdir(exist_ok=True)
        quarantine = Path(tempfile.mkdtemp(prefix="gaussian-import-failed-", dir=root / "reports"))
        shutil.move(str(root / BASE), str(quarantine / "gaussian_refit_revision"))
        print("Article activation failed; previous article restored. Derived evidence: " + str(quarantine), file=sys.stderr)
        raise


def check(root, check_tables=True, *, authority=None, presentation_root=None):
    """Validate a release, optionally against its bound historical presentation.

    A successor can supply an explicit predecessor pointer and snapshots. The
    scientific and Monte Carlo checks still use every original Gaussian file.
    Without those arguments the current presentation must match this release.
    """
    active = authority if authority is not None else json.loads((root / ACTIVE).read_text())
    presentation = root if presentation_root is None else Path(presentation_root)
    require(active["kind"] == "gaussian_correctness_refit" and active["schema"] == 1, "Unknown active scientific authority")
    base = root / active["bundle"]
    require(sha(base / "manifest.json") == active["manifest_sha256"], "Replacement manifest changed")
    manifest = json.loads((base / "manifest.json").read_text())
    require(manifest["status"] == "validated", "Replacement has not passed validation")
    for rel, expected in manifest["files"].items():
        require(sha(base / rel) == expected, "Replacement file changed: " + rel)
    source = json.loads((base / "source_manifest.json").read_text())
    check_monte_carlo_bundle(base, source)
    for rel, expected in source["submitted_figure_sha256"].items():
        require(sha(presentation / rel) == expected, "An unchanged submitted figure was altered: " + rel)
    for rel in ("aggregate.csv", "by_origin_horizon.csv", "per_time.csv"):
        preserved(read(root / "artifacts/comment2_revision/external_baselines" / rel), read(base / "comparisons" / rel), rel)
    for p in (base / "diagnostics/results").glob("*.csv"):
        old = root / "artifacts/no_refit_revision/results" / p.name
        if old.exists():
            preserved(read(old), read(p), p.name)
    require((presentation / "wileyNJD-APA.tex").read_bytes() == (base / "revised_wileyNJD-APA.tex").read_bytes(), "Current text differs from reviewed data-derived comparisons")
    require((presentation / "appendices.tex").read_bytes() == (base / "revised_appendices.tex").read_bytes(), "Current appendix differs from reviewed Gaussian computation description")
    require((presentation / "PUBLICATION_PACKAGE.json").read_bytes() == (base / "revised_PUBLICATION_PACKAGE.json").read_bytes(), "Publication display lineage is stale")
    if check_tables:
        command([sys.executable, "scripts/compact_publication.py", "--root", root, "--check"], root)
    print("Gaussian article replacement verified: 15 runs; unchanged non-Gaussian scientific rows; portable scoring evidence; current tables.")


def check_monte_carlo_bundle(base, source):
    """Validate the complete MC gate without accessing the original run storage."""
    evidence = source["monte_carlo"]
    files = evidence["files"]
    for item in files.values():
        require(sha(base / item["snapshot_relpath"]) == item["sha256"], "Retained Monte Carlo evidence changed")
    value = lambda name: json.loads((base / files[name]["snapshot_relpath"]).read_text())
    plan = json.loads((base / "workflow_acceptance/campaign.json").read_text())
    freeze = json.loads((base / "workflow_acceptance/source_freeze.json").read_text())
    require(sha(base / "workflow_acceptance/campaign.json") == freeze["campaign_sha256"] and
            files["truth"]["sha256"] == plan["verification_truth"]["copied_sha256"] and
            files["frozen_script"]["sha256"] == freeze["source"]["files"]["scripts/check_gaussian_refit_monte_carlo.R"],
            "Retained Monte Carlo campaign, source or truth changed")
    accepted = {r["run_id"]: json.loads((base / "workflow_acceptance/acceptance" / (r["run_id"] + ".json")).read_text()) for r in source["sources"]}
    predictions = {r["run_id"]: json.loads((base / "workflow_acceptance/predictions" / (r["run_id"] + ".json")).read_text()) for r in source["sources"]}
    result = monte_carlo_acceptance(plan, freeze, value("followup"), value("frozen"), value("actual"),
                                    accepted, predictions, files["frozen"]["sha256"], files["actual_script"]["sha256"])
    require(result == evidence["acceptance"], "Retained Monte Carlo acceptance summary changed")


def refresh_claims(root):
    """Regenerate reviewed prose from retained scientific inputs, preserving history."""
    check(root)
    active = json.loads((root / ACTIVE).read_text())
    base = root / active["bundle"]
    dims = {(r["cutoff"], r["model_id"]): r for r in read(base / "export/gaussian_prediction_dimensions.csv")}
    with tempfile.TemporaryDirectory(prefix="claim-baseline-") as directory:
        baseline = Path(directory)
        for name in ("wileyNJD-APA.tex", "appendices.tex"):
            (baseline / name).write_bytes((base / ("previous_" + name)).read_bytes())
        main, appendix, claims = revised_claims(baseline, read(base / "comparisons/by_origin_horizon.csv"), dims)
    if main == (root / "wileyNJD-APA.tex").read_text() and appendix == (root / "appendices.tex").read_text() and claims == json.loads((base / "claims.json").read_text()):
        print("Data-derived article comparisons already current.")
        return
    compact_manifest = json.loads((root / "artifacts/compact_publication/manifest.json").read_text())
    paths = [root / ACTIVE, root / "wileyNJD-APA.tex", root / "appendices.tex", base / "revised_wileyNJD-APA.tex",
             base / "revised_appendices.tex", base / "claims.json", base / "source_manifest.json", base / "manifest.json",
             base / "reproduce/article/promote_gaussian_refits.py", root / "artifacts/compact_publication/manifest.json",
             *(root / p for p in compact_manifest["outputs"])]
    before = {p: p.read_bytes() for p in paths}
    history = base / "claim_refresh_history" / str(len(json.loads((base / "source_manifest.json").read_text()).get("claim_refreshes", [])) + 1)
    require(not history.exists(), "Existing claim-refresh history is preserved")
    try:
        history.mkdir(parents=True)
        for name in ("revised_wileyNJD-APA.tex", "revised_appendices.tex", "claims.json"):
            (history / name).write_bytes((base / name).read_bytes())
        for path in (root / "wileyNJD-APA.tex", base / "revised_wileyNJD-APA.tex"):
            path.write_text(main)
        for path in (root / "appendices.tex", base / "revised_appendices.tex"):
            path.write_text(appendix)
        dump(base / "claims.json", claims)
        shutil.copyfile(root / "scripts/promote_gaussian_refits.py", base / "reproduce/article/promote_gaussian_refits.py")
        source = json.loads((base / "source_manifest.json").read_text())
        source.setdefault("claim_refreshes", []).append(dict(reason="Explicit pooled eight-day comparison from retained results",
             previous_main_sha256=hashlib.sha256(before[root / "wileyNJD-APA.tex"]).hexdigest(), history=str(history.relative_to(base)),
             generator_sha256=sha(root / "scripts/promote_gaussian_refits.py")))
        dump(base / "source_manifest.json", source)
        dump(base / "manifest.json", dict(schema=1, status="validated", files={str(p.relative_to(base)): sha(p)
             for p in base.rglob("*") if p.is_file() and p != base / "manifest.json"}))
        active["manifest_sha256"] = sha(base / "manifest.json")
        dump(root / ACTIVE, active)
        command([sys.executable, "scripts/compact_publication.py", "--root", root, "--refresh-sources"], root)
        check(root)
    except BaseException:
        for path, content in before.items():
            path.write_bytes(content)
        shutil.rmtree(history)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--article-root", type=Path, default=ROOT)
    p.add_argument("--campaign-root", type=Path)
    p.add_argument("--check", action="store_true")
    p.add_argument("--check-sources", action="store_true", help="Validate current scientific inputs before regenerating presentation tables")
    p.add_argument("--refresh-claims", action="store_true", help="Regenerate only data-derived text and its retained lineage after review")
    a = p.parse_args()
    if a.refresh_claims:
        require(not (a.check or a.check_sources or a.campaign_root), "Claim refresh must be requested independently")
        refresh_claims(a.article_root.resolve())
    elif a.check or a.check_sources:
        check(a.article_root.resolve(), check_tables=not a.check_sources)
    else:
        require(a.campaign_root is not None, "--campaign-root is required for import")
        import_campaign(a.article_root.resolve(), a.campaign_root.resolve())


if __name__ == "__main__":
    main()
