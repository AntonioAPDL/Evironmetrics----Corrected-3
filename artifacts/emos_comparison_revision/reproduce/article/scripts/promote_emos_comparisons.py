#!/usr/bin/env python3
"""Add validated eight-day NWM and multimodel EMOS to a preserved article release.

Preparation imports small forecast and scoring evidence. Sealing is a separate
step after the new manuscript has been reviewed. Neither step fits a model or
alters historical scientific bundles. Checks require no original fit storage.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import date, timedelta
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import sys

import promote_gaussian_refits as gaussian

ROOT = Path(__file__).resolve().parents[1]
BASE = Path("artifacts/emos_comparison_revision")
ACTIVE = Path("config/publication_authority.json")
KIND = "emos_nwm_multimodel_extension"
METHODS = ("EMOS-NWM", "EMOS-MULTI")
ORIGINS = ("20210123", "20211112", "20211221", "20220511", "20221225")
REDIRECTS = dict(gaussian.REDIRECTS, calibration="diagnostics/results/calibration_summary.csv")
RESULTS = ("scores_per_case.csv", "quantiles_per_case.csv", "intervals_per_case.csv",
           "summary_by_origin_horizon.csv", "summary_pooled.csv", "calibration_summary.csv",
           "interval_summary.csv")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2, allow_nan=False) + "\n")


def read(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    require(bool(rows), "Empty scientific table")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def safe(root, relative):
    root = Path(root).resolve()
    path = root / relative
    require(not path.is_symlink() and path.resolve().is_relative_to(root) and path.is_file(),
            "Unsafe or missing scientific evidence: " + str(relative))
    return path


def model(row):
    return row.get("model_id", row.get("model", ""))


def origin(row):
    return row.get("origin_date", row.get("cutoff_date", "")).replace("-", "")


def number(value):
    result = float(value)
    require(math.isfinite(result), "Nonfinite scientific value")
    return result


def close(actual, expected, label, *, tolerance=2e-10):
    require(math.isclose(number(actual), number(expected), rel_tol=tolerance, abs_tol=tolerance), label)


def case_key(row):
    return origin(row), model(row), int(row["lead_day"])


def expected_cases():
    return {(o, m, lead) for o in ORIGINS for m in METHODS for lead in range(1, 9)}


def unique(rows, key, expected=None, label="evidence"):
    result = {}
    for row in rows:
        k = key(row)
        require(k not in result, "Duplicate " + label + ": " + str(k))
        result[k] = row
    if expected is not None:
        require(set(result) == set(expected), "Incomplete or unexpected " + label)
    return result


def append_preserved(parent, additional, label):
    require(parent and additional and list(parent[0]) == list(additional[0]),
            "Scientific columns differ: " + label)
    require(all(model(r) not in METHODS for r in parent), "Parent already contains extension methods")
    require(all(model(r) in METHODS for r in additional), "Extension overwrites a parent method")
    return parent + additional


def check_parent(root, base):
    parent = json.loads(safe(base, "parent_authority.json").read_text())
    require(parent.get("kind") == "gaussian_correctness_refit", "Unexpected predecessor authority")
    gaussian.check(root, check_tables=False, authority=parent, presentation_root=base / "parent_presentation")
    return parent


def validate_extension(base):
    """Recompute new daily scores, intervals and calibration from retained grids."""
    raw = base / "source_export"
    acceptance = json.loads(safe(raw,"acceptance.json").read_text())
    require(acceptance.get("status") == "validated" and acceptance.get("fits") == 80 and
            set(acceptance.get("models",[])) == set(METHODS) and acceptance.get("leads") == list(range(1,9)) and
            acceptance.get("grid_points") == 2000 and acceptance.get("grid_rule") == "k/2001" and
            acceptance.get("all_source_hashes_unchanged") is True and acceptance.get("all_optimizer_checks_passed") is True and
            acceptance.get("Bayesian_fits_started") == 0,"EMOS workflow acceptance is incomplete")
    source_path = safe(raw,"source_manifest.json")
    require(sha(source_path) == acceptance["source_manifest_sha256"],"EMOS original source manifest changed")
    source = json.loads(source_path.read_text())
    require(bool(source.get("sources")),"Missing frozen EMOS fitting inputs")
    for record in source["sources"]:
        snapshot = safe(raw,record["snapshot_relpath"])
        require(sha(snapshot) == record["sha256"] and snapshot.stat().st_size == int(record["bytes"]),"Frozen EMOS fitting input changed")
    decisions = [r for r in source["sources"] if r["role"] == "input_decision"]
    require(len(decisions) == 1,"Missing explicit EMOS input decision")
    decision = json.loads(safe(raw,decisions[0]["snapshot_relpath"]).read_text())
    require(decision == acceptance.get("source_alignment_decision") and
            decision.get("decision") == "match_current_article_inputs_and_document_preprocessing" and
            decision.get("new_small_EMOS_fits_authorized") == 80 and decision.get("new_full_Bayesian_refits_authorized") is False,
            "EMOS input convention differs from the approved comparison")
    comparisons = {name: read(safe(raw, "comparisons/" + name + ".csv"))
                   for name in ("aggregate", "by_origin_horizon", "per_time")}
    daily = unique(comparisons["per_time"], case_key, expected_cases(), "EMOS daily scores")
    by_origin = unique(comparisons["by_origin_horizon"], lambda r: (origin(r), model(r), int(r["horizon_days"])),
                       {(o, m, 8) for o in ORIGINS for m in METHODS}, "EMOS origin scores")
    pooled = unique(comparisons["aggregate"], lambda r: (model(r), int(r["horizon_days"])),
                    {(m, 8) for m in METHODS}, "EMOS pooled scores")
    grids = defaultdict(list)
    for o in ORIGINS:
        path = safe(raw, "predictions/" + o + ".csv.gz")
        for row in read(path):
            require(row.get("model_id") in METHODS and 1 <= int(row["lead_day"]) <= 8,
                    "Unexpected predictive-grid case")
            grids[o, row["model_id"], int(row["lead_day"])].append((number(row["probability"]), number(row["value_log1p_cms"])))
    require(set(grids) == expected_cases(), "Incomplete predictive grids")
    grid_summary = {}
    for key, values in grids.items():
        require(len(values) == 2000, "EMOS grid must contain 2,000 values")
        values.sort()
        probabilities, x = zip(*values)
        require(all(abs(p - (i+1)/2001) < 1e-14 for i, p in enumerate(probabilities)), "EMOS probability grid changed")
        require(x == tuple(sorted(x)) and x[0] >= 0, "EMOS support or quantile ordering is invalid")
        r = daily[key]
        require(r.get("score_scale") == "log_cms_plus1" and r.get("score_method") == "quantile_check_loss_sum" and
                r.get("tau_rule") == "k_over_m_plus_1" and int(r["n_samples_nominal"]) == 2000,
                "EMOS scoring convention changed")
        target = date.fromisoformat(r["cutoff_date"]) + timedelta(days=key[2])
        require(r["forecast_date"] == target.isoformat(), "EMOS target date is misaligned")
        # Some original comparison tables intentionally omit observations. The
        # retained per-case diagnostic below supplies the same bound truth.
        grid_summary[key] = dict(probabilities=probabilities, values=x)
    results = {name: read(safe(raw, "results/" + name)) for name in RESULTS}
    score_rows = unique(results["scores_per_case.csv"], lambda r: (case_key(r), r["score_scale"]),
                        {(k, s) for k in expected_cases() for s in ("log1p_cms", "discharge_cms")}, "EMOS diagnostic scores")
    interval_rows = unique(results["intervals_per_case.csv"], lambda r: (case_key(r), r["score_scale"]),
                           {(k, s) for k in expected_cases() for s in ("log1p_cms", "discharge_cms")}, "EMOS interval cases")
    quantile_rows = unique(results["quantiles_per_case.csv"], lambda r: (case_key(r), r["score_scale"], number(r["tau"])),
                           {(k, s, t) for k in expected_cases() for s in ("log1p_cms", "discharge_cms")
                            for t in (.05, .2, .35, .5, .65, .8, .95)}, "EMOS quantile cases")
    for key, grid in grid_summary.items():
        y = number(score_rows[key, "log1p_cms"]["observed"])
        r = daily[key]
        if "observed" in r:
            close(r["observed"], y, "Comparison and diagnostic observations differ")
        grid["observed"] = y
        for scale in ("log1p_cms", "discharge_cms"):
            x = grid["values"] if scale == "log1p_cms" else tuple(math.expm1(v) for v in grid["values"])
            truth = y if scale == "log1p_cms" else math.expm1(y)
            n = len(x)
            score = math.fsum(2*(truth-v)*(p-int(truth < v)) for p, v in zip(grid["probabilities"], x))/n
            pair = math.fsum((2*i-n+1)*v for i,v in enumerate(x))
            exact = math.fsum(abs(v-truth) for v in x)/n - pair/(n*n)
            record = score_rows[key, scale]
            close(record["observed"], truth, "Diagnostic truth changed")
            close(record["original_grid_formula_score"], score, "Grid score does not reproduce")
            close(record["exact_ecdf_crps"], exact, "Exact grid score does not reproduce")
            require(not record["iid_adjusted_crps"], "Deterministic EMOS grid has an iid adjustment")
            if scale == "log1p_cms":
                close(r["crps"], score, "Reported EMOS score does not reproduce")
            for tau in (.05, .2, .35, .5, .65, .8, .95):
                # Inverse empirical CDF of a deterministic predictive grid.
                q = x[max(0, math.ceil(n*tau)-1)]
                qr = quantile_rows[key, scale, tau]
                close(qr["quantile_value"], q, "EMOS diagnostic quantile does not reproduce")
                close(qr["check_loss"], (truth-q)*(tau-int(truth < q)), "EMOS check loss does not reproduce")
                require(int(qr["hit_strict"]) == int(truth < q) and int(qr["hit_weak"]) == int(truth <= q), "EMOS reliability hits disagree")
            lo, hi = (x[math.ceil(n*p)-1] for p in (.025, .975))
            ir = interval_rows[key, scale]
            close(ir["lower"], lo, "EMOS lower interval does not reproduce")
            close(ir["upper"], hi, "EMOS upper interval does not reproduce")
            close(ir["width"], hi-lo, "EMOS interval width does not reproduce")
            close(ir["interval_score"], hi-lo+40*max(lo-truth,0)+40*max(truth-hi,0), "EMOS interval score does not reproduce")
            require((int(ir["lower_miss"]), int(ir["inside"]), int(ir["upper_miss"])) ==
                    (int(truth < lo), int(lo <= truth <= hi), int(truth > hi)), "EMOS interval classifications disagree")
    for (o,m,h), r in by_origin.items():
        require(int(r["n_valid"]) == 8, "Incomplete EMOS origin horizon")
        values = [daily[o,m,l] for l in range(1,9)]
        mean = math.fsum(number(v["crps"]) for v in values)/8
        close(r["mean_crps"], mean, "EMOS origin mean differs from daily scores")
        close(r["mean_climatology_crps"], math.fsum(number(v["climatology_crps"]) for v in values)/8, "EMOS origin climatology differs")
        close(r["crpss"], 1-mean/number(r["mean_climatology_crps"]), "EMOS origin skill differs")
    for (m,h), r in pooled.items():
        require(int(r["n_valid"]) == 40 and int(r["origins"]) == 5, "Incomplete EMOS pooled horizon")
        close(r["mean_crps"], math.fsum(number(by_origin[o,m,8]["mean_crps"]) for o in ORIGINS)/5, "EMOS pooled score differs")
        close(r["mean_climatology_crps"], math.fsum(number(by_origin[o,m,8]["mean_climatology_crps"]) for o in ORIGINS)/5, "EMOS pooled climatology differs")
        close(r["crpss"], 1-number(r["mean_crps"])/number(r["mean_climatology_crps"]), "EMOS pooled skill differs")
    scales = ("log1p_cms", "discharge_cms")
    for filename, pooled_scope in (("summary_by_origin_horizon.csv", False), ("summary_pooled.csv", True)):
        keys = {(o,m,s,8) for o in (("POOL",) if pooled_scope else ORIGINS) for m in METHODS for s in scales}
        summaries = unique(results[filename], lambda r: ("POOL" if pooled_scope else origin(r), model(r), r["score_scale"], int(r["horizon_days"])), keys, filename)
        for (o,m,s,h), r in summaries.items():
            selected = [v for (k,scale),v in score_rows.items() if scale == s and k[1] == m and (o == "POOL" or k[0] == o)]
            n = 40 if pooled_scope else 8
            require(int(r["n_expected_cases"]) == n == int(r["n_valid_cases"]), "Incomplete diagnostic summary")
            for field, daily_field in (("mean_original_grid_score", "original_grid_formula_score"), ("mean_exact_ecdf_crps", "exact_ecdf_crps")):
                close(r[field], math.fsum(number(v[daily_field]) for v in selected)/n, "Diagnostic score summary differs")
            require(not r["mean_iid_adjusted_crps"], "Deterministic EMOS summary has an iid adjustment")
            close(r["ecdf_crpss"], 1-number(r["mean_exact_ecdf_crps"])/number(r["mean_climatology_exact_ecdf_crps"]), "Diagnostic exact skill differs")
    interval_summary = unique(results["interval_summary.csv"], lambda r: (r["origin_or_pool"].replace("-", ""), model(r), r["score_scale"], int(r["horizon_days"])),
                              {(o,m,s,8) for o in (*ORIGINS,"POOL") for m in METHODS for s in scales}, "interval summaries")
    calibration = unique(results["calibration_summary.csv"], lambda r: (r["origin_or_pool"].replace("-", ""), model(r), r["score_scale"], int(r["horizon_days"]), number(r["tau"])),
                         {(o,m,s,8,t) for o in (*ORIGINS,"POOL") for m in METHODS for s in scales for t in (.05,.2,.35,.5,.65,.8,.95)}, "calibration summaries")
    for (o,m,s,h), r in interval_summary.items():
        selected = [v for (k,scale),v in interval_rows.items() if scale == s and k[1] == m and (o == "POOL" or k[0] == o)]
        n = 40 if o == "POOL" else 8
        require(int(r["n_expected"]) == n == int(r["n_valid"]), "Incomplete interval summary")
        for summary_field, daily_field in (("n_lower_miss","lower_miss"),("n_inside","inside"),("n_upper_miss","upper_miss")):
            require(int(r[summary_field]) == sum(int(v[daily_field]) for v in selected), "Interval summary counts differ")
        close(r["empirical_coverage"], int(r["n_inside"])/n, "Interval coverage summary differs")
        for sf,df in (("mean_width","width"),("mean_interval_score","interval_score")):
            close(r[sf], math.fsum(number(v[df]) for v in selected)/n, "Interval numerical summary differs")
    for (o,m,s,h,t), r in calibration.items():
        selected = [v for (k,scale,tau),v in quantile_rows.items() if scale == s and tau == t and k[1] == m and (o == "POOL" or k[0] == o)]
        n = 40 if o == "POOL" else 8
        require(int(r["n_expected"]) == n == int(r["n_valid"]), "Incomplete calibration summary")
        for sf,df in (("n_strict","hit_strict"),("n_weak","hit_weak"),("n_tie","is_exact_tie")):
            require(int(r[sf]) == sum(int(v[df]) for v in selected), "Calibration hit summary differs")
        close(r["rate_strict"], int(r["n_strict"])/n, "Calibration strict frequency differs")
        close(r["rate_weak"], int(r["n_weak"])/n, "Calibration weak frequency differs")
        close(r["mean_check_loss"], math.fsum(number(v["check_loss"]) for v in selected)/n, "Calibration loss summary differs")
    validate_fit_evidence(raw, grids, source_manifest=source)
    require(min(int(r["training_cases"]) for r in read(raw/"training_diagnostics.csv")) == acceptance["minimum_training_cases"],
            "EMOS minimum training count differs from acceptance")
    return dict(accepted_cases=80, methods=list(METHODS), horizon_days=8, grid_values=160000,
                scoring_reproduced=True, intervals_reproduced=True, quantiles_reproduced=True)


def validate_fit_evidence(raw, grids, *, source_manifest=None):
    """Bind the eighty fits to causal, unique rolling-window training pairs."""
    parameters = unique(read(safe(raw,"parameters.csv")), case_key, expected_cases(), "EMOS parameters")
    diagnostics = unique(read(safe(raw,"training_diagnostics.csv")), case_key, expected_cases(), "EMOS training diagnostics")
    pairs = defaultdict(list)
    for r in read(safe(raw,"training_pairs.csv.gz")):
        key = case_key(r)
        require(key in expected_cases(), "Unexpected EMOS training pair")
        pairs[key].append(r)
    require(set(pairs) == expected_cases(), "Incomplete EMOS training-pair proof")
    feature_inputs = None
    if source_manifest is not None:
        roles = unique(source_manifest["sources"],lambda r:r["role"],label="EMOS source role")
        def source_rows(role):
            return read(safe(raw,roles[role]["snapshot_relpath"]))
        feature_inputs = dict(nwm=unique(source_rows("nwm_features"),lambda r:(r["issue_date"],int(r["lead_day"])),label="NWM feature"),
                              glofas=unique(source_rows("glofas_features"),lambda r:(r["issue_date"],int(r["lead_day"])),label="GloFAS feature"),
                              truth=unique(source_rows("gauge_history"),lambda r:r["date"],label="Gauge historical truth"))
    for key,p in parameters.items():
        d = diagnostics[key]
        selected = pairs[key]
        require(len(selected) == int(d["training_cases"]) >= 100 and len(selected) <= 365,
                "Insufficient or inconsistent EMOS calibration cases")
        unique(selected,lambda r:r["pair_id"],label="EMOS training pair ID")
        unique(selected,lambda r:r["issue_date"],label="EMOS training issue")
        cutoff = date.fromisoformat(d["cutoff_date"])
        for r in selected:
            issue,target = date.fromisoformat(r["issue_date"]),date.fromisoformat(r["target_date"])
            require(cutoff-timedelta(days=365) <= issue < cutoff and issue < target <= cutoff and
                    target == issue+timedelta(days=key[2]), "Ineligible EMOS training date")
            require(r["nwm_family"] == d["nwm_family"], "NWM calibration version differs from fit")
            require(int(r["n_N"]) == 7 and number(r["v_N"]) >= 0 and number(r["m_N"]) >= 0,
                    "Incomplete NWM training ensemble")
            if key[1] == "EMOS-MULTI":
                require(r["glofas_family"] == d["glofas_family"] and int(r["n_G"]) == 51 and
                        number(r["v_G"]) >= 0 and number(r["m_G"]) >= 0, "Incomplete or incompatible GloFAS training ensemble")
            if feature_inputs is not None:
                close(r["observed"],feature_inputs["truth"][r["target_date"]]["Y"],"EMOS training truth differs from frozen gauge data")
                for label,source_label,suffix in (("NWM","nwm","N"),("GloFAS","glofas","G")):
                    if suffix == "G" and key[1] == "EMOS-NWM":
                        continue
                    feature = feature_inputs[source_label][r["issue_date"],key[2]]
                    require(feature["target_date"] == r["target_date"] and feature["product_family"] == r["nwm_family" if suffix == "N" else "glofas_family"],
                            label + " training feature date or version changed")
                    for column,pair_column in (("ensemble_mean","m_"+suffix),("ensemble_variance","v_"+suffix),("n_members","n_"+suffix)):
                        close(r[pair_column],feature[column],label + " training feature differs from frozen input")
        for field,column,selector in (("first_issue_date","issue_date",min),("last_issue_date","issue_date",max),
                                      ("first_target_date","target_date",min),("last_target_date","target_date",max)):
            require(d[field] == selector(r[column] for r in selected), "Training date range differs from retained pairs")
        require(int(d["converged_starts"]) >= 1 and int(d["attempted_starts"]) >= int(d["converged_starts"]),
                "EMOS optimizer has no accepted converged start")
        slopes = ("b_N","d_N") if key[1] == "EMOS-NWM" else ("b_G","b_N","d_G","d_N")
        require(all(number(p[f]) >= 0 for f in slopes) and number(p["c"]) > 0 and
                number(p["forecast_sigma"]) > 0, "Invalid EMOS parameter constraints")
        if key[1] == "EMOS-NWM":
            require(all(p[f] == "" or number(p[f]) == 0 for f in ("b_G","d_G")), "NWM-only EMOS contains GloFAS coefficients")
        close(d["selected_objective"],p["training_mean_analytic_crps"],"EMOS chosen objective differs")
        require(number(p["training_mean_analytic_crps"]) >= 0 and int(p["design_rank"]) <= int(p["design_columns"]),
                "Invalid EMOS objective or design rank")
        if feature_inputs is not None:
            feature_N = feature_inputs["nwm"][cutoff.isoformat(),key[2]]
            require(feature_N["product_family"] == d["nwm_family"] and int(feature_N["n_members"]) == 7 and
                    feature_N["target_date"] == (cutoff+timedelta(days=key[2])).isoformat(),
                    "NWM target feature version or member count differs")
            mu = number(p["a"]) + number(p["b_N"])*number(feature_N["ensemble_mean"])
            variance = number(p["c"]) + number(p["d_N"])*number(feature_N["ensemble_variance"])
            if key[1] == "EMOS-MULTI":
                feature_G = feature_inputs["glofas"][cutoff.isoformat(),key[2]]
                require(feature_G["product_family"] == d["glofas_family"] and int(feature_G["n_members"]) == 51 and
                        feature_G["target_date"] == feature_N["target_date"],
                        "GloFAS target feature version or member count differs")
                mu += number(p["b_G"])*number(feature_G["ensemble_mean"])
                variance += number(p["d_G"])*number(feature_G["ensemble_variance"])
            close(p["forecast_mu"],mu,"EMOS forecast location differs from fitted regression")
            close(p["forecast_sigma"],math.sqrt(variance),"EMOS forecast scale differs from fitted variance regression")
        # Independent distribution check at multiple interior and tail levels.
        # Scoring itself above uses only Python's standard library.
        from scipy.stats import truncnorm
        mu,sigma = number(p["forecast_mu"]),number(p["forecast_sigma"])
        ordered = sorted(grids[key])
        for index in (0,49,399,999,1599,1949,1999):
            probability,value = ordered[index]
            close(value,float(truncnorm.ppf(probability,-mu/sigma,math.inf,loc=mu,scale=sigma)),
                  "EMOS predictive grid differs from fitted truncated normal",tolerance=5e-9)


def prepare(root, runtime):
    root, runtime = Path(root).resolve(), Path(runtime).resolve()
    base = root / BASE
    require(not base.exists(), "Existing EMOS release is preserved")
    parent = json.loads((root / ACTIVE).read_text())
    require(parent.get("kind") == "gaussian_correctness_refit", "EMOS extension requires current Gaussian authority")
    # The successor renderer has a new source hash; the predecessor scientific
    # release and its exact presentation are checked without regenerating it.
    gaussian.check(root, check_tables=False)
    base.mkdir(parents=True)
    try:
        dump(base / "parent_authority.json", parent)
        parent_base = root / parent["bundle"]
        for name in ("wileyNJD-APA.tex", "appendices.tex", "PUBLICATION_PACKAGE.json"):
            path = base / "parent_presentation" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(parent_base / ("revised_" + name), path)
        source = json.loads((parent_base / "source_manifest.json").read_text())
        for rel, expected in source["submitted_figure_sha256"].items():
            require(sha(root / rel) == expected, "Parent submitted figure changed")
            path = base / "parent_presentation" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, path)
        require(runtime.is_dir(), "Missing EMOS export directory")
        paths = [p for p in runtime.rglob("*") if p.is_file()]
        require(len(paths) <= 256 and sum(p.stat().st_size for p in paths) <= 128*1024*1024,
                "EMOS export exceeds compact retention limit")
        for path in paths:
            if path.is_file():
                require(not path.is_symlink() and path.resolve().is_relative_to(runtime) and
                        path.stat().st_size <= 64*1024*1024, "Unsafe or oversized EMOS export")
                target = base / "source_export" / path.relative_to(runtime)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
        evidence = validate_extension(base)
        for name in ("aggregate.csv", "by_origin_horizon.csv", "per_time.csv"):
            write(base / "comparisons" / name, append_preserved(read(parent_base / "comparisons" / name), read(base / "source_export/comparisons" / name), name))
        for name in RESULTS:
            write(base / "diagnostics/results" / name, append_preserved(read(parent_base / "diagnostics/results" / name), read(base / "source_export/results" / name), name))
        dump(base / "acceptance.json", dict(kind=KIND, state="prepared", parent_manifest_sha256=parent["manifest_sha256"], **evidence))
        print("EMOS scientific evidence prepared; current authority and manuscript are unchanged.")
    except BaseException:
        shutil.rmtree(base)
        raise


def validate_merged(root, base, parent):
    parent_base = root / parent["bundle"]
    for relative in ("comparisons/aggregate.csv", "comparisons/by_origin_horizon.csv", "comparisons/per_time.csv",
                     *("diagnostics/results/" + n for n in RESULTS)):
        merged = read(safe(base, relative))
        old = read(safe(parent_base, relative))
        require([r for r in merged if model(r) not in METHODS] == old, "Inherited scientific rows changed: " + relative)
        source_rel = relative.replace("diagnostics/results/", "results/")
        require([r for r in merged if model(r) in METHODS] == read(safe(base / "source_export", source_rel)),
                "Imported EMOS rows changed: " + relative)
    # Validate that the common truth and climatology come from the parent.
    prior = unique(read(parent_base / "comparisons/per_time.csv"), case_key)
    for r in read(base / "source_export/comparisons/per_time.csv"):
        key = (origin(r), "CLIM-SEASONAL", int(r["lead_day"]))
        close(r["climatology_crps"], prior[key]["crps"], "EMOS climatology denominator changed")
    old_truth = {(origin(r), int(r["lead_day"])): number(r["observed"])
                 for r in read(parent_base / "diagnostics/results/scores_per_case.csv") if r["score_scale"] == "log1p_cms"}
    for r in read(base / "source_export/results/scores_per_case.csv"):
        if r["score_scale"] == "log1p_cms":
            close(r["observed"], old_truth[origin(r), int(r["lead_day"])], "EMOS verification truth differs from parent")
    for name, pooled in (("summary_by_origin_horizon.csv",False),("summary_pooled.csv",True)):
        references = {(origin(r) if not pooled else "POOL",r["score_scale"]):r for r in read(parent_base / "diagnostics/results" / name)
                      if model(r) == "CLIM-SEASONAL" and int(r["horizon_days"]) == 8}
        for r in read(base / "source_export/results" / name):
            reference = references["POOL" if pooled else origin(r),r["score_scale"]]
            close(r["mean_climatology_exact_ecdf_crps"],reference["mean_exact_ecdf_crps"],"EMOS exact climatology denominator differs from parent")


def grouped_comparisons(base):
    """All-method comparisons on identical eight-day cases, without refitting."""
    import compact_publication as compact
    rows = [r for r in read(base / "diagnostics/results/scores_per_case.csv") if int(r["lead_day"]) <= 8]
    lookup = unique(rows,lambda r:(origin(r),model(r),int(r["lead_day"]),r["score_scale"]),
                    {(o,m,h,s) for o in ORIGINS for m in compact.ALL_METHODS for h in range(1,9)
                     for s in ("log1p_cms","discharge_cms")},"common-horizon comparative cases")
    outputs = {}
    for name in ("score_by_lead.csv","score_by_calendar_group.csv"):
        groups = defaultdict(list)
        for (o,m,h,s),r in lookup.items():
            if name == "score_by_lead.csv":
                label = h
            else:
                month = date.fromisoformat(r["target_date"]).month
                label = "October-April" if month in (10,11,12,1,2,3,4) else "May-September"
            groups[m,s,label].append(r)
        summaries=[]
        for (m,s,label),selected in sorted(groups.items()):
            references = [lookup[origin(r),"CLIM-SEASONAL",int(r["lead_day"]),s] for r in selected]
            n = len(selected)
            require(n in (5,8,32),"Unexpected common-horizon group size")
            mean_grid = math.fsum(number(r["original_grid_formula_score"]) for r in selected)/n
            mean_exact = math.fsum(number(r["exact_ecdf_crps"]) for r in selected)/n
            reference_grid = math.fsum(number(r["original_grid_formula_score"]) for r in references)/n
            reference_exact = math.fsum(number(r["exact_ecdf_crps"]) for r in references)/n
            summaries.append(dict(model_id=m,score_scale=s,horizon_days=8,
                                  **{("lead_day" if name == "score_by_lead.csv" else "calendar_group"):label},
                                  n_cases=n,n_origins=len({origin(r) for r in selected}),
                                  mean_original_grid_score=mean_grid,mean_exact_ecdf_crps=mean_exact,
                                  mean_climatology_grid_score=reference_grid,mean_climatology_exact_ecdf_crps=reference_exact,
                                  grid_crpss=1-mean_grid/reference_grid,ecdf_crpss=1-mean_exact/reference_exact,
                                  mean_median_absolute_error=math.fsum(number(r["median_absolute_error"]) for r in selected)/n))
        outputs[name] = summaries
    return outputs


def write_grouped_comparisons(base):
    for name,rows in grouped_comparisons(base).items():
        write(base / "derived_comparisons" / name,rows)
    dump(base / "derived_comparisons/definition.json",dict(horizon_days=8,methods=16,
         input_sha256=sha(base / "diagnostics/results/scores_per_case.csv"),
         calendar_groups={"October-April":[10,11,12,1,2,3,4],"May-September":[5,6,7,8,9]},
         origin_counts={"October-April":4,"May-September":1},
         interpretation="Descriptive calendar comparisons on matched cases; daily forecasts and calendar groups are not independent seasonal replicates."))


def validate_retained_reviews(base):
    raw = base / "source_export"
    portable = base / "portable_replay"
    manifest = json.loads(safe(portable,"manifest.json").read_text())
    require(manifest.get("kind") == "EMOS_portable_fit_replay_source_freeze" and
            manifest.get("original_execution_sources_preserved") is True and manifest.get("original_execution_repeated") is False and
            manifest.get("original_export_source_manifest_sha256") == sha(raw/"source_manifest.json") and
            manifest.get("original_export_checksums_sha256") == sha(raw/"SHA256SUMS.csv"),"Portable EMOS replay source binding differs")
    for rel,record in manifest["source_files"].items():
        p = safe(portable,rel)
        require(sha(p) == record["sha256"] and p.stat().st_size == int(record["bytes"]),"Portable EMOS replay source changed")
    preflight = json.loads(safe(portable,"preflight.json").read_text())
    require(sha(portable/"preflight.json") == manifest["preflight_sha256"] and preflight == manifest["preflight"] and
            preflight.get("status") == "preflight_passed" and preflight.get("eligible_fits") == 80 and
            preflight.get("fits_started") == 0 and preflight.get("output_written") is False,"Portable EMOS fit preflight differs")
    source = json.loads((raw/"source_manifest.json").read_text())
    roles = {r["role"]:r for r in source["sources"]}
    for role,relative in (("helpers","R/environmetrics/emos_comparison_helpers.R"),
                          ("original_TN_helpers","scripts/build_comment2_external_baselines.R"),
                          ("original_scoring_helpers","R/environmetrics/no_refit_review_helpers.R"),
                          ("configuration","config/emos_nwm_multimodel_20261208.json")):
        require(sha(portable/relative) == roles[role]["sha256"],"Portable EMOS statistical definitions changed")
    review = json.loads(safe(base,"independent_review/independent_emos_review.json").read_text())
    require(review.get("status") in ("passed","passed_with_reported_tail_limitation") and review.get("fits_reviewed") == 80 and
            review.get("new_model_fits_started_by_this_review") == 0 and review.get("minimum_training_cases") == preflight["minimum_training_cases"],
            "Independent EMOS review is incomplete")
    for field in ("all_training_case_sets_reconstructed","all_targets_mature_by_cutoff_date","all_training_issues_precede_cutoff",
                  "all_family_filters_match_current_origin","all_portable_input_snapshot_hashes_match_source_manifest","no_future_verification_outcomes_in_exported_training_pairs"):
        require(review.get(field) is True,"Independent EMOS review failed: " + field)
    for field,threshold in (("max_training_predictor_error",1e-8),("max_training_objective_error",1e-8),
                            ("max_R_vs_scipy_quantile_error_log1p",1e-8),("max_score_reconstruction_error",1e-7),
                            ("max_R_analytic_vs_CDF_integral_error",1e-8)):
        require(0 <= number(review[field]) <= threshold,"Independent EMOS review numerical check failed: " + field)
    require(review["source_manifest_sha256"] == sha(raw/"source_manifest.csv") and
            review["parameters_sha256"] == sha(raw/"parameters.csv") and review["training_pairs_sha256"] == sha(raw/"training_pairs.csv.gz") and
            review["review_script"]["sha256"] == sha(base/"independent_review/independent_emos_review.py"),
            "Independent EMOS review evidence binding changed")


def retain_validation(root,runtime):
    base = Path(root).resolve() / BASE
    runtime = Path(runtime).resolve()
    require(not (base/"manifest.json").exists(),"Sealed EMOS validation evidence is preserved")
    require(not (base/"portable_replay").exists() and not (base/"independent_review").exists(),"Existing validation evidence is preserved")
    source = runtime / "portable_fit_replay_r01"
    files = [p for p in source.rglob("*") if p.is_file()]
    require(files and sum(p.stat().st_size for p in files) < 4*1024*1024,"Missing or oversized portable EMOS sources")
    try:
        for p in files:
            require(not p.is_symlink() and p.resolve().is_relative_to(source),"Unsafe portable EMOS source")
            destination = base / "portable_replay" / p.relative_to(source)
            destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,destination)
        reviews = {"independent_emos_review_portable_r02.json":"independent_emos_review.json",
                   "independent_emos_review.py":"independent_emos_review.py",
                   "independent_emos_review_environment_portable_r02.json":"environment.json",
                   "independent_emos_review_relocation_r02.json":"relocation_receipt.json"}
        for source_name,name in reviews.items():
            destination = base / "independent_review" / name
            destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(safe(runtime,source_name),destination)
        for p in (runtime/"independent_review_executed_v1").iterdir():
            destination = base / "independent_review/executed_v1" / p.name
            destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(safe(p.parent,p.name),destination)
        validate_retained_reviews(base)
    except BaseException:
        shutil.rmtree(base/"portable_replay",ignore_errors=True)
        shutil.rmtree(base/"independent_review",ignore_errors=True)
        raise
    print("Portable EMOS fitting source and independent review retained and verified.")


def render_presentation(root):
    """Render the expanded reliability comparison and its declared source paths."""
    root = Path(root).resolve()
    base = root / BASE
    require(not (base / "manifest.json").exists(), "Sealed EMOS presentation is preserved")
    parent = check_parent(root, base)
    validate_extension(base)
    validate_merged(root, base, parent)
    validate_retained_reviews(base)
    write_grouped_comparisons(base)
    import compact_publication as compact
    inputs = {k:str(BASE/v) for k,v in REDIRECTS.items()}
    previews = compact.render_tables(compact.load(root,refresh_sources=True,preview_inputs=inputs))
    for rel,blob in previews.items():
        (root/rel).write_bytes(blob)
    dump(base/"preview_table_contract.json",dict(status="review_preview_before_authority_activation",inputs={rel:sha(root/rel) for rel in inputs.values()},
                                                outputs={rel:sha(root/rel) for rel in previews}))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = read(base / "diagnostics/results/calibration_summary.csv")
    lookup = {(r["model_id"],int(r["horizon_days"]),number(r["tau"])):r for r in rows
              if r["origin_or_pool"] == "POOL" and r["score_scale"] == "log1p_cms"}
    styles = [("exAL-M-T1","exAL-M-T1","#222222","o","-"),
              ("RAW-GLOFAS","Raw GloFAS","#0072B2","^",(0,(4,3))),
              ("RAW-NWS","Raw NWM","#D55E00","s",(0,(4,2,1,2))),
              ("EMOS-GLOFAS","GloFAS EMOS","#009E73","D",(0,(7,3))),
              ("CLIM-SEASONAL","Seasonal climatology","#CC79A7","x",(0,(1,3))),
              ("EMOS-NWM","NWM EMOS","#8C564B","v",(0,(4,2,1,2))),
              ("EMOS-MULTI","Multimodel EMOS","#9467BD","P",(0,(2,2)))]
    probabilities = (.05,.2,.35,.5,.65,.8,.95)
    with plt.rc_context({"font.size":16,"axes.labelsize":17,"axes.titlesize":16,"legend.fontsize":15.5,"svg.hashsalt":"emos-reliability-20261208"}):
        figure,axes = plt.subplots(1,2,figsize=(12,7.8),sharey=True)
        handles=[]
        for ax,h,n in zip(axes,(8,28),(40,140)):
            ax.set_title(f"{'Eight' if h == 8 else '28'} days ({n} verification dates)",pad=12)
            ax.plot([-.05,1.05],[-.05,1.05],color="#999999",linewidth=1.2)
            for m,label,color,marker,linestyle in styles:
                if h == 28 and m in ("RAW-NWS",*METHODS):
                    continue
                selected = [lookup[m,h,t] for t in probabilities]
                require(all(int(r["n_valid"]) == n for r in selected), "Reliability plot has incomplete cases")
                line, = ax.plot(probabilities,[number(r["rate_weak"]) for r in selected],label=label,color=color,marker=marker,
                                linestyle=linestyle,linewidth=1.9,markersize=6)
                if h == 8:
                    handles.append(line)
            ax.set_xlim(-.05,1.05);ax.set_ylim(-.05,1.05)
            ax.set_xticks(probabilities,[f"{t:.2f}" for t in probabilities]);ax.set_yticks([i/5 for i in range(6)])
            ax.grid(color="#E5E5E5",linewidth=1);ax.set_axisbelow(True)
            for spine in ax.spines.values():
                spine.set_color("#666666")
        axes[0].set_ylabel("Observed proportion at or below forecast quantile")
        figure.supxlabel("Nominal quantile probability",y=.225)
        figure.legend(handles=handles,loc="lower center",ncol=3,frameon=False,bbox_to_anchor=(.51,.035),columnspacing=2)
        figure.subplots_adjust(left=.085,right=.985,top=.92,bottom=.30,wspace=.06)
        figure.savefig(root / "Figures/manuscript/no_refit_quantile_reliability.png",dpi=185,metadata={"Software":"promote_emos_comparisons.py"})
        plt.close(figure)
    package = json.loads((base / "parent_presentation/PUBLICATION_PACKAGE.json").read_text())
    redirects = {"main_aggregate":"comparisons/aggregate.csv", "main_calibration":"diagnostics/results/interval_summary.csv",
                 "si_origin_crps":"comparisons/by_origin_horizon.csv", "si_exact_score_sensitivity":"diagnostics/results/summary_pooled.csv",
                 "si_discharge_score":"diagnostics/results/summary_pooled.csv", "si_origin_coverage":"diagnostics/results/interval_summary.csv",
                 "main_reliability":"diagnostics/results/calibration_summary.csv"}
    for asset in package["submitted_assets"]:
        if asset["id"] in redirects:
            asset["sources"] = [str(BASE / redirects[asset["id"]])]
    package["submitted_assets"].append(dict(document="main",scope="appendix",id="si_eight_day_quantile_loss",kind="table",
                                           label="tab:eight_day_quantile_loss",path="tables/compact_publication/si_eight_day_quantile_loss.tex",
                                           sources=[str(BASE / "diagnostics/results/calibration_summary.csv")]))
    package.setdefault("additional_retained_evidence",[]).append(dict(disposition="repository",id="emos_nwm_multimodel_extension",
                                                                      path=str(BASE / "acceptance.json"),note="Eighty lead-specific fits add NWM and multimodel EMOS; predecessor results are preserved."))
    dump(root / "PUBLICATION_PACKAGE.json",package)
    dump(base / "reliability_plot_contract.json",dict(generator="scripts/promote_emos_comparisons.py",generator_sha256=sha(root / "scripts/promote_emos_comparisons.py"),
                                                       input_sha256=sha(base / "diagnostics/results/calibration_summary.csv"),
                                                       output_sha256=sha(root / "Figures/manuscript/no_refit_quantile_reliability.png"),
                                                       methods_by_horizon={"8":[s[0] for s in styles],"28":[s[0] for s in styles if s[0] not in ("RAW-NWS",*METHODS)]},
                                                       statistic="rate_weak",rates=[dict(model_id=m,horizon_days=h,tau=t,rate_weak=lookup[m,h,t]["rate_weak"])
                                                                                    for m,h,t in sorted(lookup) if m in [s[0] for s in styles]]))
    print("Expanded reliability figure and publication inventory rendered; scientific authority is unchanged.")


def check(root, *, check_tables=True):
    root = Path(root).resolve()
    active = json.loads((root / ACTIVE).read_text())
    require(active.get("kind") == KIND and active.get("schema") == 1 and active.get("bundle") == str(BASE), "Unknown EMOS authority")
    base = root / BASE
    manifest = json.loads(safe(base, "manifest.json").read_text())
    require(sha(base / "manifest.json") == active["manifest_sha256"] and manifest.get("status") == "validated", "EMOS manifest changed")
    for rel, expected in manifest["files"].items():
        require(sha(safe(base, rel)) == expected, "EMOS release evidence changed: " + rel)
    parent = check_parent(root, base)
    validate_extension(base)
    validate_merged(root, base, parent)
    validate_retained_reviews(base)
    for name,expected in grouped_comparisons(base).items():
        retained=read(safe(base,"derived_comparisons/"+name))
        require(len(retained) == len(expected),"Incomplete common-horizon grouped comparisons")
        for actual,row in zip(retained,expected):
            require(list(actual) == list(row),"Grouped comparison columns changed")
            for field,value in row.items():
                if isinstance(value,(int,float)):
                    close(actual[field],value,"Grouped comparison does not reproduce")
                else:
                    require(actual[field] == value,"Grouped comparison identity changed")
    for rel, expected in manifest["current_presentation"].items():
        require(sha(safe(root, rel)) == expected, "EMOS current presentation changed: " + rel)
    for rel, expected in manifest["article_code"].items():
        require(sha(safe(root,rel)) == expected, "EMOS publication code changed: " + rel)
    require(active["draw_counts"] == parent["draw_counts"], "Inherited Gaussian draw counts changed")
    require(active["compact_inputs"] == {k: str(BASE / v) for k,v in REDIRECTS.items()}, "EMOS display input lineage changed")
    if check_tables:
        gaussian.command([sys.executable, "scripts/compact_publication.py", "--root", root, "--check"], root)
    print("EMOS extension verified: 80 new fits; inherited results preserved; scores and predictive diagnostics reproduced.")


def seal(root):
    root = Path(root).resolve()
    base = root / BASE
    require(not (base / "manifest.json").exists(), "Sealed EMOS release is preserved")
    parent = check_parent(root, base)
    evidence = validate_extension(base)
    validate_merged(root, base, parent)
    validate_retained_reviews(base)
    presentation = ("wileyNJD-APA.tex", "appendices.tex", "wileyNJD-APA.bib", "PUBLICATION_PACKAGE.json", "Figures/manuscript/no_refit_quantile_reliability.png")
    old_figures = json.loads((root / parent["bundle"] / "source_manifest.json").read_text())["submitted_figure_sha256"]
    for rel, expected in old_figures.items():
        if rel != "Figures/manuscript/no_refit_quantile_reliability.png":
            require(sha(root / rel) == expected,"Unchanged article figure differs from predecessor: " + rel)
    for rel in presentation:
        target = base / "reviewed_presentation" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(safe(root, rel), target)
    code = ("scripts/promote_emos_comparisons.py","scripts/promote_gaussian_refits.py","scripts/compact_publication.py","scripts/active_publication.py")
    for rel in code:
        target = base / "reproduce/article" / rel
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(safe(root,rel),target)
    folders = (root / "tables/compact_publication",root / "artifacts/compact_publication")
    before = {p:p.read_bytes() for folder in folders for p in folder.rglob("*") if p.is_file()}
    before[root/ACTIVE] = (root/ACTIVE).read_bytes()
    previous_acceptance = (base/"acceptance.json").read_bytes()
    try:
        dump(base / "acceptance.json", dict(kind=KIND, state="validated", parent_manifest_sha256=parent["manifest_sha256"], **evidence))
        manifest = dict(schema=1, status="validated", files={str(p.relative_to(base)): sha(p) for p in base.rglob("*") if p.is_file() and p != base / "manifest.json"},
                        current_presentation={rel: sha(root / rel) for rel in {*presentation,*old_figures}},article_code={rel:sha(root/rel) for rel in code})
        dump(base / "manifest.json", manifest)
        active = dict(schema=1, kind=KIND, bundle=str(BASE), manifest_sha256=sha(base / "manifest.json"),
                      compact_inputs={k: str(BASE / v) for k,v in REDIRECTS.items()}, draw_counts=parent["draw_counts"],
                      parent_authority=str(BASE / "parent_authority.json"))
        dump(root / ACTIVE, active)
        gaussian.command([sys.executable, "scripts/compact_publication.py", "--root", root, "--refresh-sources"], root)
        check(root)
    except BaseException:
        for folder in folders:
            for p in folder.rglob("*"):
                if p.is_file() and p not in before:
                    p.unlink()
        for p,blob in before.items():
            p.write_bytes(blob)
        (base/"acceptance.json").write_bytes(previous_acceptance)
        (base/"manifest.json").unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article-root", type=Path, default=ROOT)
    parser.add_argument("--runtime-root", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare", action="store_true")
    group.add_argument("--seal", action="store_true")
    group.add_argument("--render-presentation", action="store_true")
    group.add_argument("--retain-validation", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--check-sources", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        require(args.runtime_root is not None, "Preparation requires an explicit runtime export")
        prepare(args.article_root, args.runtime_root)
    elif args.retain_validation:
        require(args.runtime_root is not None,"Validation retention requires the explicit runtime root")
        retain_validation(args.article_root,args.runtime_root)
    elif args.render_presentation:
        render_presentation(args.article_root)
    elif args.seal:
        seal(args.article_root)
    else:
        check(args.article_root, check_tables=not args.check_sources)


if __name__ == "__main__":
    main()
