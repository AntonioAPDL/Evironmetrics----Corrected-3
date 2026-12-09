#!/usr/bin/env Rscript
# Fit only the new eight-day EMOS references. Existing forecasts, fitted
# Bayesian models and the original GloFAS EMOS reference are read-only inputs.

emos_load_sources <- function(root, environment) {
  for (relative in c("scripts/build_comment2_external_baselines.R", "R/environmetrics/no_refit_review_helpers.R",
                     "R/environmetrics/emos_comparison_helpers.R"))
    sys.source(file.path(root, relative), envir = environment)
}

emos_summaries <- function(scores, quantiles, intervals, climatology, origins) {
  score_summary <- function(pool) {
    keys <- c("model_id", if (!pool) "origin_date", "score_scale")
    out <- nrf_groups(scores, keys, function(z) data.frame(horizon_days = 8L,
      n_expected_cases = if (pool) length(origins) * 8L else 8L, n_valid_cases = nrow(z),
      mean_original_grid_score = mean(z$original_grid_formula_score), mean_exact_ecdf_crps = mean(z$exact_ecdf_crps),
      mean_iid_adjusted_crps = NA_real_, adjustment_status = "not_applicable_deterministic_grid",
      representation_kind = "deterministic_quantile_grid", mean_median_absolute_error = mean(z$median_absolute_error)))
    if (pool) out$origin_or_pool <- "POOL"
    out$mean_climatology_exact_ecdf_crps <- vapply(seq_len(nrow(out)), function(i) {
      ref <- climatology[climatology$score_scale == out$score_scale[[i]] &
        if (pool) TRUE else climatology$origin_date == out$origin_date[[i]], , drop = FALSE]
      mean(ref$exact_ecdf_crps)
    }, numeric(1))
    out$ecdf_crpss <- 1 - out$mean_exact_ecdf_crps / out$mean_climatology_exact_ecdf_crps
    out$comparison_case_set_id <- nrf_case_set(if (pool) "POOL" else out$origin_date, 8L)
    out$climatology_representation_id <- if (pool) "CLIM-SEASONAL__five_frozen_grids" else
      paste0(gsub("-", "", out$origin_date), "__CLIM-SEASONAL")
    c2_assert(all(out$n_valid_cases == out$n_expected_cases) && all(is.finite(out$ecdf_crpss)), "Incomplete matched score summary")
    out
  }
  calibration <- function(pool) {
    x <- quantiles; x$origin_or_pool <- if (pool) "POOL" else x$origin_date
    nrf_groups(x, c("model_id", "origin_or_pool", "score_scale", "tau", "quantile_definition"), function(z) data.frame(
      horizon_days = 8L, n_expected = if (pool) length(origins) * 8L else 8L, n_valid = nrow(z),
      n_strict = sum(z$hit_strict), n_weak = sum(z$hit_weak), n_tie = sum(z$is_exact_tie),
      rate_strict = mean(z$hit_strict), rate_weak = mean(z$hit_weak), nominal_tau = z$tau[[1L]],
      mean_check_loss = mean(z$check_loss), case_set_id = nrf_case_set(z$origin_or_pool[[1L]], 8L)))
  }
  interval_summary <- function(pool) {
    x <- intervals; x$origin_or_pool <- if (pool) "POOL" else x$origin_date
    nrf_groups(x, c("model_id", "origin_or_pool", "score_scale", "interval_definition"), function(z) data.frame(
      horizon_days = 8L, n_expected = if (pool) length(origins) * 8L else 8L, n_valid = nrow(z),
      n_lower_miss = sum(z$lower_miss), n_inside = sum(z$inside), n_upper_miss = sum(z$upper_miss),
      empirical_coverage = mean(z$inside), mean_width = mean(z$width), mean_interval_score = mean(z$interval_score),
      case_set_id = nrf_case_set(z$origin_or_pool[[1L]], 8L)))
  }
  list(summary_by_origin_horizon = score_summary(FALSE), summary_pooled = score_summary(TRUE),
    calibration_summary = nrf_bind(list(calibration(FALSE), calibration(TRUE))),
    interval_summary = nrf_bind(list(interval_summary(FALSE), interval_summary(TRUE))))
}

emos_snapshot_sources <- function(bundle) {
  bundle <- normalizePath(bundle, mustWork = TRUE)
  manifest <- jsonlite::fromJSON(file.path(bundle, "source_manifest.json"), simplifyVector = FALSE)
  c2_assert(manifest$schema_version == 1L && length(manifest$sources) >= 16L, "Unsupported EMOS replay source manifest")
  roles <- vapply(manifest$sources, `[[`, character(1), "role")
  c2_assert(!anyDuplicated(roles), "Duplicate replay source role")
  paths <- vapply(manifest$sources, function(entry) {
    relative <- entry$snapshot_relpath
    c2_assert(is.character(relative) && length(relative) == 1L && !grepl("^/|(^|/)\\.\\.(/|$)", relative), "Unsafe replay snapshot path")
    path <- normalizePath(file.path(bundle, relative), mustWork = TRUE)
    c2_assert(startsWith(path, paste0(bundle, "/")) && c2_hash(path) == entry$sha256 &&
      unname(file.info(path)$size) == entry$bytes, "EMOS replay snapshot hash or size mismatch")
    path
  }, character(1))
  setNames(paths, roles)
}

emos_build <- function(root, config_path = NULL, nwm_path = NULL, reference_inputs = NULL,
                       prediction_directory = NULL, decision_path = NULL, output = NULL,
                       replay_bundle = NULL, validate_only = FALSE) {
  for (package in c("jsonlite", "digest")) c2_assert(requireNamespace(package, quietly = TRUE), paste("Missing package", package))
  replay_sources <- if (is.null(replay_bundle)) NULL else emos_snapshot_sources(replay_bundle)
  if (!is.null(replay_sources)) {
    config_path <- replay_sources[["configuration"]]; nwm_path <- replay_sources[["nwm_features"]]
    decision_path <- replay_sources[["input_decision"]]
  }
  settings <- jsonlite::fromJSON(config_path)
  c2_assert(settings$schema_version == 1L && identical(settings$methods, c("EMOS-NWM", "EMOS-MULTI")) &&
    settings$horizon_days == 8L && settings$evaluation_points == 2000L && settings$variance_ddof == 1L &&
    settings$training_issue_days == 365L && settings$minimum_cases_per_lead >= 100L &&
    !isTRUE(settings$fair_score_adjustment), "Unsupported EMOS experiment contract")
  if (!validate_only) c2_assert(!is.null(output) && !file.exists(output), "Output directory must be new")
  source_paths <- if (!is.null(replay_sources)) replay_sources else c(configuration = config_path, nwm_features = nwm_path, input_decision = decision_path,
    nwm_qualification = file.path(dirname(decision_path), "nwm_input_parity.json"),
    glofas_features = file.path(reference_inputs, "forecast_features.csv.gz"),
    gauge_history = file.path(reference_inputs, "usgs_history.csv.gz"),
    gauge_verification = file.path(reference_inputs, "usgs_verification.csv"),
    retained_glofas_parameters = file.path(dirname(reference_inputs), "parameters.csv"),
    setNames(file.path(prediction_directory, paste0(gsub("-", "", settings$origins), ".rds")), paste0("climatology_", gsub("-", "", settings$origins))),
    builder = file.path(root, "scripts/build_emos_nwm_multimodel.R"),
    helpers = file.path(root, "R/environmetrics/emos_comparison_helpers.R"),
    original_TN_helpers = file.path(root, "scripts/build_comment2_external_baselines.R"),
    original_scoring_helpers = file.path(root, "R/environmetrics/no_refit_review_helpers.R"))
  c2_assert(all(file.exists(source_paths)), "A required immutable input is missing")
  qualification <- jsonlite::fromJSON(source_paths[["nwm_qualification"]], simplifyVector = FALSE)
  c2_assert(isTRUE(qualification$article_280_cells_reproduced) && isTRUE(qualification$all_output_source_hashes_verified),
    "NWM archive-to-article qualification has not passed")
  evidence_roles <- c("inputs_manifest", "preparation_config", "alignment_preflight")
  for (role in evidence_roles) {
    evidence <- qualification[[role]]
    path <- if (is.null(replay_sources)) evidence$path else source_paths[[paste0("nwm_", role)]]
    c2_assert(is.list(evidence) && file.exists(path) && c2_hash(path) == evidence$sha256,
      paste("NWM qualification dependency changed", role))
    source_paths[[paste0("nwm_", role)]] <- path
  }
  nwm_manifest <- jsonlite::fromJSON(source_paths[["nwm_inputs_manifest"]], simplifyVector = FALSE)
  c2_assert(c2_hash(nwm_path) == nwm_manifest$outputs[["nwm_features.csv"]]$sha256,
    "NWM feature file differs from its qualified manifest")
  if (!is.null(replay_sources)) {
    # The original execution remains an immutable dependency. The replay driver
    # adds path-independent source resolution; the scientific helpers must match.
    if (!"original_execution_builder" %in% names(source_paths))
      source_paths[["original_execution_builder"]] <- source_paths[["builder"]]
    source_paths[["builder"]] <- file.path(root, "scripts/build_emos_nwm_multimodel.R")
    for (pair in list(c("helpers", "R/environmetrics/emos_comparison_helpers.R"),
                      c("original_TN_helpers", "scripts/build_comment2_external_baselines.R"),
                      c("original_scoring_helpers", "R/environmetrics/no_refit_review_helpers.R")))
      c2_assert(c2_hash(source_paths[[pair[[1L]]]]) == c2_hash(file.path(root, pair[[2L]])),
        "Replay statistical helper differs from the original execution")
  }
  sources <- do.call(rbind, lapply(names(source_paths), function(role) c2_source_row(source_paths[[role]], role)))
  decision <- jsonlite::fromJSON(decision_path, simplifyVector = FALSE)
  c2_assert(identical(decision$kind, "emos_input_alignment_decision") &&
    identical(decision$decision, "match_current_article_inputs_and_document_preprocessing") &&
    identical(decision$authorized_by, "explicit_user_reply") && decision$new_small_EMOS_fits_authorized == 80L,
    "An explicit source-alignment decision is required")
  history <- c2_read(source_paths[["gauge_history"]]); truth <- c2_read(source_paths[["gauge_verification"]])
  nwm <- c2_read(nwm_path); glofas <- c2_read(source_paths[["glofas_features"]]); glofas$member_count <- glofas$n_members
  input_feature_rows <- nrow(nwm)
  c2_assert("eligible_declared_support" %in% names(nwm), "NWM source eligibility is undeclared")
  eligible <- tolower(as.character(nwm$eligible_declared_support))
  c2_assert(all(eligible %in% c("true", "false")), "Unknown NWM support eligibility flag")
  nwm <- nwm[eligible == "true", , drop = FALSE]
  c2_assert(all(nwm$predictor_scale == "log1p_cms") && all(nwm$effective_issue_hour_utc == 0L) &&
    all(nwm$source_issue_hour_utc == 12L), "NWM feature timing or transformation differs from the approved reference convention")
  nwm <- emos_validate_features(nwm, "N", settings); glofas <- emos_validate_features(glofas, "G", settings)
  c2_assert(all(is.finite(c(history$Y, history$discharge_cms))) &&
    max(abs(log1p(history$discharge_cms) - history$Y)) < 1e-12 &&
    max(abs(log1p(truth$discharge_cms) - truth$Y)) < 1e-12, "Gauge transformation mismatch")
  old_parameters <- c2_read(source_paths[["retained_glofas_parameters"]])
  c2_assert(nrow(old_parameters) == 140L && !anyDuplicated(paste(old_parameters$cutoff_date, old_parameters$lead_day)) &&
    all(is.finite(as.matrix(old_parameters[c("a", "b", "c", "d")]))) && all(old_parameters$c > 0) &&
    all(old_parameters$b >= 0) && all(old_parameters$d >= 0), "Invalid or repeated retained GloFAS fit")
  for (origin in settings$origins) {
    baseline <- readRDS(source_paths[[paste0("climatology_", gsub("-", "", origin))]])
    matrix <- baseline$predictions[["CLIM-SEASONAL"]]
    c2_assert(identical(baseline$probabilities, seq_len(2000L) / 2001) &&
      identical(baseline$dates, as.character(as.Date(origin) + seq_len(28L))) &&
      identical(dim(matrix), c(2000L, 28L)) && all(is.finite(matrix)) && all(matrix >= 0) &&
      all(apply(matrix, 2L, function(x) all(diff(x) >= 0))), "Invalid frozen climatology grid")
  }
  preflight_rows <- list()
  for (origin in settings$origins) for (lead in seq_len(8L)) for (model in settings$methods) {
    c2_assert(sum(nwm$issue_date == origin & nwm$lead_day == lead) == 1L &&
      sum(glofas$issue_date == origin & glofas$lead_day == lead) == 1L, "Missing unique current forecast moments")
    train <- emos_training(history[history$date <= origin, , drop = FALSE], nwm, glofas, origin, lead, settings, model == "EMOS-MULTI")
    preflight_rows[[length(preflight_rows) + 1L]] <- data.frame(origin = origin, lead_day = lead,
      model = model, training_cases = nrow(train), last_target_date = max(train$target_date))
  }
  if (validate_only) {
    c2_source_check(sources)
    result <- list(status = "preflight_passed", source_mode = if (is.null(replay_sources)) "original_inputs" else "portable_role_resolved_snapshots",
      eligible_fits = nrow(nrf_bind(preflight_rows)), minimum_training_cases = min(nrf_bind(preflight_rows)$training_cases),
      source_hashes_verified = nrow(sources), fits_started = 0L, output_written = FALSE)
    cat(jsonlite::toJSON(result, auto_unbox = TRUE, pretty = TRUE), "\n")
    return(invisible(result))
  }
  dir.create(output, recursive = TRUE)
  for (part in c("inputs", "predictions", "results", "comparisons", "reproduce")) dir.create(file.path(output, part))
  snapshots <- sources
  snapshots$snapshot_relpath <- ""
  for (i in seq_len(nrow(sources))) {
    destination <- file.path(if (sources$role[[i]] %in% c("builder", "helpers", "original_TN_helpers", "original_scoring_helpers")) "reproduce" else "inputs",
      paste0(sources$role[[i]], "__", basename(sources$source_path[[i]])))
    c2_assert(file.copy(sources$source_path[[i]], file.path(output, destination), overwrite = FALSE), "Input snapshot failed")
    c2_assert(c2_hash(file.path(output, destination)) == sources$sha256[[i]], "Input snapshot hash mismatch")
    snapshots$snapshot_relpath[[i]] <- destination
  }
  c2_write(snapshots, file.path(output, "source_manifest.csv"))
  c2_json(list(schema_version = 1L, sources = lapply(seq_len(nrow(snapshots)), function(i) as.list(snapshots[i, ])),
    source_alignment_decision = decision, feature_rows_received = input_feature_rows,
    feature_rows_eligible = nrow(nwm), feature_rows_excluded_for_declared_missing_support = input_feature_rows - nrow(nwm)),
    file.path(output, "source_manifest.json"))
  p <- seq_len(2000L) / 2001; all_cases <- all_scores <- all_quantiles <- all_intervals <- list()
  parameters <- diagnostics <- attempts <- pairs <- representations <- reference_scores <- list()
  fit_count <- 0L
  for (origin in settings$origins) {
    message("EMOS comparisons at ", origin)
    dates <- as.character(as.Date(origin) + seq_len(8L)); h <- history[history$date <= origin, , drop = FALSE]
    matrices <- setNames(lapply(settings$methods, function(x) matrix(NA_real_, 2000L, 8L)), settings$methods)
    for (lead in seq_len(8L)) {
      n_current <- nwm[nwm$issue_date == origin & nwm$lead_day == lead, , drop = FALSE]
      g_current <- glofas[glofas$issue_date == origin & glofas$lead_day == lead, , drop = FALSE]
      c2_assert(nrow(n_current) == 1L && nrow(g_current) == 1L, "Missing unique current forecast moments")
      old <- old_parameters[old_parameters$cutoff_date == origin & old_parameters$lead_day == lead, , drop = FALSE]
      c2_assert(nrow(old) == 1L, "Missing retained GloFAS parameter seed")
      fitted_nwm <- NULL
      for (model in settings$methods) {
        multi <- model == "EMOS-MULTI"
        train <- emos_training(h, nwm, glofas, origin, lead, settings, multi)
        nested <- if (multi) list(retained_NWM = emos_nested_start(fitted_nwm$theta, "N"),
          retained_GloFAS = emos_nested_start(c(old$a, old$b, log(old$c), old$d), "G")) else list()
        fit <- emos_fit(train, settings, multi, nested)
        if (!multi) fitted_nwm <- fit
        current <- if (multi) data.frame(m_G = g_current$ensemble_mean, m_N = n_current$ensemble_mean,
          v_G = g_current$ensemble_variance, v_N = n_current$ensemble_variance) else
          data.frame(m_N = n_current$ensemble_mean, v_N = n_current$ensemble_variance)
        design <- emos_design(current, multi); forecast <- emos_parameters(fit$theta, design$mean, design$variance)
        matrices[[model]][, lead] <- c2_qtnorm(p, forecast$mu, forecast$sigma)
        prefix <- data.frame(cutoff_date = origin, lead_day = lead, model = model)
        fit_count <- fit_count + 1L
        parameters[[fit_count]] <- data.frame(prefix, a = unname(fit$theta[["a"]]),
          b_G = if (multi) unname(fit$theta[["b_G"]]) else NA_real_, b_N = unname(fit$theta[["b_N"]]),
          c = exp(unname(fit$theta[["log_c"]])), d_G = if (multi) unname(fit$theta[["d_G"]]) else NA_real_,
          d_N = unname(fit$theta[["d_N"]]), training_mean_analytic_crps = fit$objective,
          selected_start = fit$selected_start, projected_gradient = fit$projected_gradient,
          projected_gradient_raw = fit$projected_gradient_raw, active_bounds = fit$active_bounds,
          design_rank = fit$design_rank, design_columns = fit$design_columns,
          forecast_mu = forecast$mu, forecast_sigma = forecast$sigma)
        diagnostics[[fit_count]] <- data.frame(prefix, training_cases = nrow(train),
          first_issue_date = min(train$issue_date), last_issue_date = max(train$issue_date),
          first_target_date = min(train$target_date), last_target_date = max(train$target_date),
          nwm_family = unique(train$nwm_family), glofas_family = if (multi) unique(train$glofas_family) else "not_used",
          converged_starts = sum(fit$attempts$converged), attempted_starts = nrow(fit$attempts),
          selected_objective = fit$objective, projected_gradient = fit$projected_gradient,
          projected_gradient_raw = fit$projected_gradient_raw, active_bounds = fit$active_bounds)
        attempts[[fit_count]] <- cbind(prefix, fit$attempts)
        for (name in c("glofas_family", "m_G", "v_G", "n_G")) if (!name %in% names(train)) train[[name]] <- if (name == "glofas_family") "not_used" else NA_real_
        train$model <- model; train$cutoff_date <- origin
        pairs[[fit_count]] <- train[, c("cutoff_date", "model", "pair_id", "issue_date", "target_date", "lead_day",
          "nwm_family", "glofas_family", "m_N", "v_N", "n_N", "m_G", "v_G", "n_G", "observed")]
        c2_json(list(status = "running", completed_fits = fit_count, total_fits = 80L,
          last_origin = origin, last_lead = lead, last_model = model, updated_utc = format(Sys.time(), tz = "UTC", usetz = TRUE)),
          file.path(output, "status.json"))
        message("  ", model, " lead ", lead, ": n=", nrow(train), "; objective=", signif(fit$objective, 6))
      }
    }
    # Verification enters only after all distributions at the origin are fitted.
    for (model in settings$methods) {
      result <- emos_cases(model, origin, matrices[[model]], truth, settings)
      all_cases[[length(all_cases) + 1L]] <- result$forecast_cases
      all_scores[[length(all_scores) + 1L]] <- result$scores_per_case
      all_quantiles[[length(all_quantiles) + 1L]] <- result$quantiles_per_case
      all_intervals[[length(all_intervals) + 1L]] <- result$intervals_per_case
    }
    pred_file <- file.path(output, "predictions", paste0(gsub("-", "", origin), ".rds"))
    saveRDS(list(probabilities = p, dates = dates, predictions = matrices), pred_file, compress = "xz", version = 2)
    csv_rows <- lapply(settings$methods, function(model) data.frame(model_id = model,
      lead_day = rep(seq_len(8), each = 2000), probability = rep(p, 8), value_log1p_cms = as.vector(matrices[[model]])))
    c2_write(nrf_bind(csv_rows), sub("\\.rds$", ".csv.gz", pred_file))
    for (model in settings$methods) representations[[length(representations) + 1L]] <- data.frame(
      representation_id = paste0(gsub("-", "", origin), "__", model), model_id = model, origin_date = origin,
      source_run_id = "emos_nwm_multimodel_20261208", original_source_path = normalizePath(pred_file),
      input_snapshot_relpath = paste0("predictions/", basename(pred_file)), source_sha256 = c2_hash(pred_file),
      representation_kind = "deterministic_quantile_grid", source_scale = "log1p_cms", available_leads = 8L,
      n_values_nominal = 2000L, n_random_draws = 0L, grid_probability_rule = "k/2001; k=1,...,2000",
      equal_weight_definition = "all_stored_values_with_multiplicity", reader_kind = "external_list_rds", object_key = model,
      generator_evidence_id = "new_EMOS_inverse_cdf_grid", adjustment_status = "not_applicable_deterministic_grid")
    ref <- readRDS(source_paths[[paste0("climatology_", gsub("-", "", origin))]])
    c2_assert(identical(ref$probabilities, p) && identical(ref$dates[seq_len(8)], dates), "Frozen climatology dates/grid differ")
    reference_scores[[origin]] <- emos_cases("CLIM-SEASONAL", origin, ref$predictions[["CLIM-SEASONAL"]][, seq_len(8), drop = FALSE], truth, settings)$scores_per_case
  }
  cases <- nrf_bind(all_cases); scores <- nrf_bind(all_scores); quantiles <- nrf_bind(all_quantiles); intervals <- nrf_bind(all_intervals)
  ref <- nrf_bind(reference_scores)
  summaries <- emos_summaries(scores, quantiles, intervals, ref, settings$origins)
  outputs <- c(list(forecast_cases = cases, representations = nrf_bind(representations), scores_per_case = scores,
    quantiles_per_case = quantiles, intervals_per_case = intervals), summaries)
  for (name in names(outputs)) c2_write(outputs[[name]], file.path(output, "results", paste0(name, ".csv")))
  key <- function(z) paste(z$origin_date, z$lead_day, z$score_scale)
  scored_log <- scores[scores$score_scale == "log1p_cms", ]; reference <- ref[ref$score_scale == "log1p_cms", ]
  daily <- data.frame(cutoff_date = scored_log$origin_date, model = scored_log$model_id, forecast_date = scored_log$target_date,
    lead_day = scored_log$lead_day, crps = scored_log$original_grid_formula_score, n_samples_nominal = 2000L,
    score_method = "quantile_check_loss_sum", tau_rule = "k_over_m_plus_1", score_scale = "log_cms_plus1",
    source_class = "new_external_baseline", source_path = "computed_from_frozen_EMOS_inputs",
    climatology_crps = reference$original_grid_formula_score[match(key(scored_log), key(reference))])
  comparisons <- c2_aggregate(daily, 8L)
  for (name in c("per_time", "by_origin_horizon", "aggregate")) c2_write(
    if (name == "per_time") daily else if (name == "by_origin_horizon") comparisons$by_origin else comparisons$aggregate,
    file.path(output, "comparisons", paste0(name, ".csv")))
  for (item in c("parameters", "training_diagnostics", "optimizer_attempts")) c2_write(
    switch(item, parameters = nrf_bind(parameters), training_diagnostics = nrf_bind(diagnostics), optimizer_attempts = nrf_bind(attempts)),
    file.path(output, paste0(item, ".csv")))
  c2_write(nrf_bind(pairs), file.path(output, "training_pairs.csv.gz"))
  # Small descriptive summaries retain case counts and never choose settings.
  descriptive <- scores
  descriptive$calendar_group <- ifelse(as.integer(format(as.Date(descriptive$target_date), "%m")) %in% settings$wet_months,
    "October-April", "May-September")
  group_summary <- function(keys) nrf_groups(descriptive, c("model_id", "score_scale", keys), function(z) data.frame(
    n_cases = nrow(z), n_origins = length(unique(z$origin_date)),
    mean_original_grid_score = mean(z$original_grid_formula_score), mean_exact_ecdf_crps = mean(z$exact_ecdf_crps),
    mean_median_absolute_error = mean(z$median_absolute_error)))
  c2_write(group_summary("lead_day"), file.path(output, "results/score_by_lead.csv"))
  c2_write(group_summary("calendar_group"), file.path(output, "results/score_by_calendar_group.csv"))
  c2_source_check(sources)
  c2_assert(fit_count == 80L && nrow(scores) == 160L && nrow(quantiles) == 1120L && nrow(intervals) == 160L &&
    all(summaries$calibration_summary$n_weak == summaries$calibration_summary$n_strict + summaries$calibration_summary$n_tie) &&
    all(summaries$interval_summary$n_lower_miss + summaries$interval_summary$n_inside + summaries$interval_summary$n_upper_miss == summaries$interval_summary$n_valid),
    "Incomplete EMOS output or event-count identity")
  c2_json(list(schema_version = 1L, status = "validated", fits = fit_count, models = settings$methods,
    origins = settings$origins, leads = 1:8, grid_points = 2000L, grid_rule = "k/2001",
    minimum_training_cases = min(nrf_bind(diagnostics)$training_cases), all_source_hashes_unchanged = TRUE,
    all_optimizer_checks_passed = TRUE, source_alignment_decision = decision,
    existing_GloFAS_EMOS_fits_recomputed = FALSE, Bayesian_fits_started = 0L, source_manifest_sha256 = c2_hash(file.path(output, "source_manifest.json")),
    interpretation = "Additional references for the existing five-origin article experiment; no independent new Bayesian experiment."),
    file.path(output, "acceptance.json"))
  c2_json(list(status = "complete", completed_fits = fit_count, total_fits = 80L,
    updated_utc = format(Sys.time(), tz = "UTC", usetz = TRUE)), file.path(output, "status.json"))
  files <- list.files(output, recursive = TRUE, full.names = TRUE); files <- files[!dir.exists(files)]
  c2_write(data.frame(file = substring(files, nchar(output) + 2L), sha256 = vapply(files, c2_hash, character(1)),
    bytes = file.info(files)$size), file.path(output, "SHA256SUMS.csv"))
  message("Validated 80 new EMOS fits: ", output)
  invisible(outputs)
}

emos_main <- function() {
  script <- normalizePath(sub("^--file=", "", grep("^--file=", commandArgs(), value = TRUE)[[1L]]), mustWork = TRUE)
  root <- dirname(dirname(script)); environment <- environment(emos_build)
  emos_load_sources(root, environment)
  args <- commandArgs(trailingOnly = TRUE)
  validate_only <- "--validate-only" %in% args
  args <- args[args != "--validate-only"]
  required <- c("--config", "--nwm-features", "--reference-inputs", "--climatology-predictions", "--input-decision", "--output-root")
  allowed <- c(required, "--replay-bundle")
  c2_assert(length(args) > 0L && length(args) %% 2L == 0L && all(args[seq.int(1L, length(args), 2L)] %in% allowed) &&
    !anyDuplicated(args[seq.int(1L, length(args), 2L)]), paste("Required options:", paste(required, collapse = " ")))
  opts <- setNames(args[seq.int(2L, length(args), 2L)], args[seq.int(1L, length(args), 2L)])
  Sys.setenv(OPENBLAS_NUM_THREADS = "1", OMP_NUM_THREADS = "1", MKL_NUM_THREADS = "1", VECLIB_MAXIMUM_THREADS = "1")
  if (requireNamespace("RhpcBLASctl", quietly = TRUE)) RhpcBLASctl::blas_set_num_threads(1L)
  if ("--replay-bundle" %in% names(opts)) {
    c2_assert(all(names(opts) %in% c("--replay-bundle", "--output-root")), "Replay mode accepts only its bundle, output and validation switch")
    c2_assert(validate_only || "--output-root" %in% names(opts), "Replay fitting requires a fresh output directory")
    emos_build(root, replay_bundle = normalizePath(opts[["--replay-bundle"]]), validate_only = validate_only,
      output = if ("--output-root" %in% names(opts)) normalizePath(opts[["--output-root"]], mustWork = FALSE) else NULL)
  } else {
    for (key in if (validate_only) setdiff(required, "--output-root") else required)
      c2_assert(key %in% names(opts), paste("Missing option", key))
    emos_build(root, normalizePath(opts[["--config"]]), normalizePath(opts[["--nwm-features"]]),
      normalizePath(opts[["--reference-inputs"]]), normalizePath(opts[["--climatology-predictions"]]),
      normalizePath(opts[["--input-decision"]]),
      if ("--output-root" %in% names(opts)) normalizePath(opts[["--output-root"]], mustWork = FALSE) else NULL,
      validate_only = validate_only)
  }
}
if (sys.nframe() == 0L) emos_main()
