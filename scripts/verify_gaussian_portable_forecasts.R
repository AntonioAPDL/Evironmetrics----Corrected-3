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
  results[[row$run_id]] <- list(passed = TRUE, exact_cache_identity = TRUE,
    full_fit_loaded = FALSE, historical_arrays_included = FALSE,
    prediction_sha256 = sha(cache_path), portable_sha256 = sha(portable_path))
}
jsonlite::write_json(list(passed = TRUE, verified_cases = length(results),
  all_paths_resolved_inside_bundle = TRUE, cases = results), args[[2]],
  pretty = TRUE, auto_unbox = TRUE, digits = 17)
cat("Portable article forecasts independently verified:", length(results), "cases\n")
