#!/usr/bin/env Rscript
# Reproduce retained Gaussian forecasts using only the portable article bundle.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 2L) stop("Expected Gaussian bundle root and output JSON")
bundle <- normalizePath(args[[1]], mustWork = TRUE)
source(file.path(bundle, "reproduce/forecast_distributions/02_helpers_core.R"))
Sys.unsetenv(c("UNIFIED_NDLM_FORECAST_DRAWS", "UNIFIED_NDLM_FORECAST_RESAMPLE", "UNIFIED_NDLM_FORECAST_SEED"))
sha <- function(path) strsplit(system2("sha256sum", shQuote(path), stdout = TRUE), " ", fixed = TRUE)[[1]][[1]]
sources <- read.csv(file.path(bundle, "sources.csv"), stringsAsFactors = FALSE)
representations <- read.csv(file.path(bundle, "diagnostics/inputs/representations.csv"), stringsAsFactors = FALSE)
stopifnot(nrow(sources) == 15L, !anyDuplicated(sources$run_id))
results <- list()
mc_directory <- file.path(bundle, "workflow_acceptance/monte_carlo")
mc <- actual_mc <- truth <- NULL
mc_streams_verified <- 0L
if (dir.exists(mc_directory)) {
  files <- jsonlite::read_json(file.path(mc_directory, "source_files.json"), simplifyVector = FALSE)
  local_file <- function(name) file.path(bundle, files[[name]]$snapshot_relpath)
  for (ex in parse(local_file("frozen_script"))) {
    if (is.call(ex) && identical(ex[[1]], as.name("<-")) && is.symbol(ex[[2]]) &&
        as.character(ex[[2]]) %in% c("mc_scores", "mc_empirical_crps", "mc_relative_changes")) eval(ex)
  }
  mc <- jsonlite::read_json(local_file("frozen"), simplifyVector = FALSE)
  actual_mc <- jsonlite::read_json(local_file("actual"), simplifyVector = FALSE)
  truth <- read.csv(local_file("truth"), check.names = FALSE)
  truth$date <- as.Date(truth$date)
  compare_summary <- function(draws, expected, y_raw) {
    current <- rbind(transform(mc_scores(log1p(y_raw), draws, "article.mc.log1p")$summary, score_scale = "log1p_cms"),
                     transform(mc_scores(y_raw, expm1(draws), "article.mc.cms")$summary, score_scale = "raw_cms"))
    expected <- do.call(rbind, lapply(expected, function(x) as.data.frame(x, stringsAsFactors = FALSE)))
    key <- function(x) paste(x$score_scale, x$method, x$horizon_days, sep = "|")
    ix <- match(key(current), key(expected))
    stopifnot(nrow(current) == 12L, nrow(expected) == 12L, !anyNA(ix),
              max(abs(current$mean_crps - expected$mean_crps[ix]) / pmax(1, abs(expected$mean_crps[ix]))) <= 1e-12)
  }
}
for (i in seq_len(nrow(sources))) {
  row <- sources[i, ]
  metadata_path <- file.path(bundle, "forecast_distributions", paste0(row$run_id, ".json"))
  metadata <- jsonlite::read_json(metadata_path, simplifyVector = FALSE)
  portable_path <- file.path(bundle, "forecast_distributions", paste0(row$run_id, ".rds"))
  representation <- representations[representations$source_run_id == row$run_id, ]
  stopifnot(nrow(representation) == 1L,
            identical(sha(portable_path), metadata$portable_sha256),
            identical(sha(metadata_path), row$portable_metadata_sha256))
  cache_path <- file.path(bundle, "diagnostics", representation$input_snapshot_relpath)
  stopifnot(identical(sha(cache_path), metadata$actual_cache_sha256))
  portable <- readRDS(portable_path)
  stopifnot(!any(c("sm", "sC", "exps", "exps2", "vars", "forecast_mean_draws_loglog1p",
                  "predictive_draws_loglog1p") %in% names(portable)))
  actual <- readRDS(cache_path)
  forecast <- post_ndlm_fitted_predictive_draws(
    portable, n_samp = as.integer(metadata$production_draws), resample = TRUE,
    seed = as.integer(metadata$production_seed),
    family = if (identical(metadata$family, "ndlm_univar_keep")) "univariate" else "multivariate",
    context = paste0("article.portable.", row$run_id))
  stopifnot(identical(dim(actual), c(as.integer(metadata$production_draws), 28L)),
            identical(forecast$predictive_log1p, actual),
            identical(sha(portable_path), metadata$portable_sha256),
            identical(sha(cache_path), metadata$actual_cache_sha256))
  if (!is.null(mc)) {
    dates <- as.Date(unlist(metadata$forecast_dates))
    ix <- match(dates, truth$date); stopifnot(!anyNA(ix))
    y_raw <- truth$discharge_cms[ix]
    compare_summary(actual, actual_mc$cases[[row$run_id]]$actual_summary, y_raw)
    samples <- mc$cases[[row$run_id]]$samples
    if (!is.null(actual_mc$cases[[row$run_id]]$additional_samples))
      samples$actual_cache_additional <- actual_mc$cases[[row$run_id]]$additional_samples
    for (sample in samples) {
      generated <- post_ndlm_fitted_predictive_draws(portable,
        n_samp = as.integer(sample$n_draws), resample = TRUE, seed = as.integer(sample$seed),
        family = if (identical(metadata$family, "ndlm_univar_keep")) "univariate" else "multivariate",
        context = paste0("article.portable.mc.", row$run_id))$predictive_log1p
      compare_summary(generated, sample$summary, y_raw)
      mc_streams_verified <- mc_streams_verified + 1L
    }
  }
  results[[row$run_id]] <- list(passed = TRUE, exact_cache_identity = TRUE,
    full_fit_loaded = FALSE, historical_arrays_included = FALSE,
    prediction_sha256 = sha(cache_path), portable_sha256 = sha(portable_path))
}
jsonlite::write_json(list(passed = TRUE, verified_cases = length(results),
  all_paths_resolved_inside_bundle = TRUE, monte_carlo_sample_streams_verified = mc_streams_verified, cases = results), args[[2]],
  pretty = TRUE, auto_unbox = TRUE, digits = 17)
cat("Portable article forecasts independently verified:", length(results), "cases\n")
