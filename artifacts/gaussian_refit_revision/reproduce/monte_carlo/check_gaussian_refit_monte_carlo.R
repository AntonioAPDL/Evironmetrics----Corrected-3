#!/usr/bin/env Rscript
# Predictive Monte Carlo sensitivity conditional on retained, accepted fits.
# No parameter fitting, model selection, publication changes or cache writes.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 2L || length(args) > 3L) {
  stop("Usage: check_gaussian_refit_monte_carlo.R CAMPAIGN_JSON OUTPUT_JSON [RUN_ID]")
}
script_arg <- grep("^--file=", commandArgs(), value = TRUE)
repo_root <- dirname(dirname(normalizePath(sub("^--file=", "", script_arg[[1L]]))))
source(file.path(repo_root, "R/environmetrics/02_helpers_core.R"))
Sys.unsetenv(c("UNIFIED_NDLM_FORECAST_DRAWS", "UNIFIED_NDLM_FORECAST_RESAMPLE", "UNIFIED_NDLM_FORECAST_SEED"))
campaign_path <- normalizePath(args[[1L]], mustWork = TRUE)
campaign <- jsonlite::read_json(campaign_path, simplifyVector = FALSE)
status_path <- file.path(dirname(campaign_path), "status.json")
status <- jsonlite::read_json(status_path, simplifyVector = FALSE)
output_path <- args[[2L]]
sha <- function(path) strsplit(system2("sha256sum", shQuote(path), stdout = TRUE), " ", fixed = TRUE)[[1L]][[1L]]

# This exact empirical-distribution score uses the order-statistic identity for
# E|X-X'|/2, independently of the production quantile-loss implementation.
mc_empirical_crps <- function(y, draws) {
  vapply(seq_len(ncol(draws)), function(h) {
    x <- sort(draws[, h]); n <- length(x)
    mean(abs(x - y[[h]])) - sum((2 * seq_len(n) - n - 1) * x) / n^2
  }, numeric(1))
}

mc_scores <- function(y, draws, context) {
  stopifnot(nrow(draws) >= 2L, ncol(draws) == 28L, all(is.finite(draws)),
    length(y) == 28L, all(is.finite(y)))
  production <- post_crps_quantile_approx(y, draws, context)$crps
  independent <- vapply(seq_len(ncol(draws)), function(h) {
    ordered <- sort(draws[, h]); tau <- seq_along(ordered) / (length(ordered) + 1)
    error <- y[[h]] - ordered
    2 * mean((tau - as.numeric(error < 0)) * error)
  }, numeric(1))
  # Relative tolerance prevents a discharge-unit scale change from introducing
  # an arbitrary hard absolute tolerance into the independent identity check.
  identity_error <- max(abs(production - independent) / pmax(1, abs(independent)))
  if (identity_error > 1e-12) stop("Independent quantile-loss identity failed: ", context)
  probs <- c(0.05, 0.2, 0.35, 0.5, 0.65, 0.8, 0.95)
  seven <- vapply(seq_len(ncol(draws)), function(h) {
    q <- stats::quantile(draws[, h], probs, names = FALSE, type = 7)
    error <- y[[h]] - q
    2 * mean((probs - as.numeric(error < 0)) * error)
  }, numeric(1))
  methods <- list(production_quantile_grid = production,
    empirical_distribution = mc_empirical_crps(y, draws),
    seven_quantile_grid = seven)
  rows <- do.call(rbind, lapply(names(methods), function(method) {
    do.call(rbind, lapply(c(8L, 28L), function(horizon) {
      data.frame(method = method, horizon_days = horizon,
        mean_crps = mean(methods[[method]][seq_len(horizon)]), stringsAsFactors = FALSE)
    }))
  }))
  list(summary = rows, daily = methods, independent_identity_max_relative_error = identity_error)
}

mc_relative_changes <- function(a, b) {
  key <- function(x) paste(x$score_scale, x$method, x$horizon_days, sep = "|")
  stopifnot(identical(key(a), key(b)))
  data.frame(score_scale = a$score_scale, method = a$method, horizon_days = a$horizon_days,
    smaller_draws = a$n_draws, larger_draws = b$n_draws,
    mean_crps_smaller = a$mean_crps, mean_crps_larger = b$mean_crps,
    absolute_difference = abs(b$mean_crps - a$mean_crps),
    relative_difference = abs(b$mean_crps - a$mean_crps) / pmax(abs(b$mean_crps), 1e-12),
    stringsAsFactors = FALSE)
}

truth_path <- campaign$verification_truth$copied_path
if (!identical(sha(truth_path), campaign$verification_truth$copied_sha256)) stop("Frozen verification truth changed")
truth <- utils::read.csv(truth_path, check.names = FALSE)
truth$date <- as.Date(truth$date)
cases <- campaign$cases
if (length(args) == 3L) cases <- Filter(function(x) identical(x$run_id, args[[3L]]), cases)
if (!length(cases)) stop("No matching campaign cases")
records <- list(); comparison_rows <- list(); skipped <- list()
for (case in cases) {
  if (!identical(status$cases[[case$run_id]]$status, "accepted")) {
    skipped[[case$run_id]] <- "not accepted; no Monte Carlo comparison performed"
    next
  }
  tryCatch({
  uni <- identical(case$family, "ndlm_univar_keep")
  suffix <- if (uni) "50_NDLM_univar_synth_DISC" else "50_NDLM_synth_DISC"
  fit_path <- file.path(case$run_root, "fit", case$model_key, "outputs", paste0("DISC_variables_", suffix, ".RData"))
  before_hash <- sha(fit_path)
  env <- new.env(parent = emptyenv()); load(fit_path, envir = env)
  theta <- get(paste0("new.theta.out_", suffix), env, inherits = FALSE)
  dates <- seq(as.Date(case$expected_end) + 1L, by = "day", length.out = 28L)
  indexes <- match(dates, truth$date)
  if (anyNA(indexes) || any(!is.finite(truth$discharge_cms[indexes]))) stop("Missing verification truth: ", case$run_id)
  y_raw <- truth$discharge_cms[indexes]
  y_log <- log1p(y_raw)
  sample_case <- function(n_draws, seed) {
    generated <- post_ndlm_fitted_predictive_draws(theta, n_samp = n_draws,
      resample = TRUE, seed = seed, family = if (uni) "univariate" else "multivariate",
      context = paste0("mc.", case$run_id))
    log_draws <- generated$predictive_log1p
    stopifnot(identical(dim(log_draws), c(as.integer(n_draws), 28L)), all(is.finite(log_draws)))
    # Match the article's declared inverse transformation exactly. Truncation
    # would change the fitted predictive distribution and its discharge score.
    raw_draws <- expm1(log_draws)
    log_scores <- mc_scores(y_log, log_draws, paste0(case$run_id, ".log1p"))
    raw_scores <- mc_scores(y_raw, raw_draws, paste0(case$run_id, ".cms"))
    summary <- rbind(transform(log_scores$summary, score_scale = "log1p_cms"),
      transform(raw_scores$summary, score_scale = "raw_cms"))
    summary$n_draws <- n_draws; summary$seed <- seed
    list(n_draws = n_draws, seed = seed, summary = summary,
      daily_crps = list(log1p_cms = log_scores$daily, raw_cms = raw_scores$daily),
      forecast_draw_control = generated$forecast_draw_control,
      predictive_method = generated$predictive_method, gauge_projection = generated$gauge_projection,
      independent_identity_max_relative_error = max(log_scores$independent_identity_max_relative_error,
        raw_scores$independent_identity_max_relative_error))
  }
  base <- sample_case(4096L, 777L)
  larger <- sample_case(8192L, 12345L)
  first <- mc_relative_changes(base$summary, larger$summary)
  # The fixed seven-quantile diagnostic is retained but does not control sample
  # escalation; production and exact empirical-distribution CRPS do.
  primary <- first$method != "seven_quantile_grid"
  escalate <- any(first$relative_difference[primary] > 0.01)
  samples <- list(base = base, larger = larger)
  comparisons <- list(`4096_vs_8192` = first)
  last <- first; final <- larger
  if (escalate) {
    largest <- sample_case(16384L, 24691L)
    last <- mc_relative_changes(larger$summary, largest$summary)
    samples$largest <- largest; comparisons$`8192_vs_16384` <- last
    final <- largest
  }
  stopifnot(identical(before_hash, sha(fit_path)))
  latest <- final$summary
  latest$run_id <- case$run_id; latest$cutoff <- case$cutoff; latest$family <- case$family
  latest$mc_absolute_change <- last$absolute_difference
  comparison_rows[[case$run_id]] <- latest
  records[[case$run_id]] <- list(cutoff = case$cutoff, family = case$family,
    computation_completed = TRUE,
    fit_path = fit_path, fit_sha256 = before_hash, verification_dates = as.character(dates),
    samples = samples, comparisons = comparisons, escalated_to_16384 = escalate,
    primary_change_at_most_one_percent = all(last$relative_difference[last$method != "seven_quantile_grid"] <= 0.01),
    interpretation = "Independent Monte Carlo sensitivity conditional on this retained fit; no posterior accuracy or performance guarantee.")
  cat("CHECKED", case$run_id, "final_draws", final$n_draws, "escalated", escalate, "\n")
  rm(env, theta, samples, base, larger); gc(verbose = FALSE)
  }, error = function(e) {
    records[[case$run_id]] <<- list(cutoff = case$cutoff, family = case$family,
      computation_completed = FALSE, error = conditionMessage(e))
    cat("FAILED", case$run_id, conditionMessage(e), "\n")
  })
}

near_ties <- list()
if (length(comparison_rows)) {
  all_scores <- do.call(rbind, comparison_rows)
  groups <- split(all_scores, interaction(all_scores$cutoff, all_scores$score_scale,
    all_scores$method, all_scores$horizon_days, drop = TRUE))
  for (group in groups) {
    if (nrow(group) < 2L) next
    pairs <- utils::combn(seq_len(nrow(group)), 2L)
    for (j in seq_len(ncol(pairs))) {
      a <- group[pairs[1L, j], ]; b <- group[pairs[2L, j], ]
      difference <- a$mean_crps - b$mean_crps
      threshold <- max(a$mc_absolute_change + b$mc_absolute_change,
        0.01 * max(abs(a$mean_crps), abs(b$mean_crps)))
      if (abs(difference) <= threshold) {
        near_ties[[length(near_ties) + 1L]] <- list(cutoff = a$cutoff,
          score_scale = a$score_scale, method = a$method, horizon_days = a$horizon_days,
          family_a = a$family, family_b = b$family, mean_score_difference_a_minus_b = difference,
          descriptive_near_tie_threshold = threshold,
          interpretation = "Score difference is small relative to the observed Monte Carlo change or one percent; no forced ranking.")
      }
    }
  }
}
successful <- sum(vapply(records, function(x) isTRUE(x$computation_completed), logical(1)))
result <- list(completed = successful == length(cases), checked_cases = length(records), successful_cases = successful,
  requested_cases = length(cases), skipped_cases = skipped, cases = records, descriptive_near_ties = near_ties,
  checked_utc = format(Sys.time(), tz = "UTC", usetz = TRUE),
  campaign_path = campaign_path, campaign_sha256 = sha(campaign_path),
  script_sha256 = sha(sub("^--file=", "", script_arg[[1L]])),
  core_helper_sha256 = sha(file.path(repo_root, "R/environmetrics/02_helpers_core.R")),
  verification_truth_sha256 = sha(truth_path),
  definitions = list(production_quantile_grid = "2/m times sum of check losses at sorted draws and tau=k/(m+1)",
    empirical_distribution = "mean absolute observation error minus half the exact empirical pairwise absolute difference",
    seven_quantile_grid = "2/7 times sum of check losses at type-7 quantiles .05,.2,.35,.5,.65,.8,.95; additional diagnostic",
    raw_cms_transform = "expm1(draw on log1p scale)", sample_dependence = "marginal_per_lead",
    escalation = "16384 independent draws if any 4096-versus-8192 production or empirical mean CRPS changes by more than one percent",
    limitations = "A two-stream sensitivity comparison is descriptive and is not a Monte Carlo confidence interval."),
  publication_changed = FALSE, parameter_fitting_performed = FALSE)
dir.create(dirname(output_path), recursive = TRUE, showWarnings = FALSE)
jsonlite::write_json(result, output_path, pretty = TRUE, auto_unbox = TRUE, digits = 17, null = "null", na = "null")
