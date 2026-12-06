#!/usr/bin/env Rscript
# Read saved corrected Gaussian predictions; no fitting or random generation.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 3L) stop("Usage: export_gaussian_refit_predictions.R article_root sources.csv output_dir")
article <- normalizePath(args[[1L]], mustWork = TRUE)
sources <- utils::read.csv(args[[2L]], stringsAsFactors = FALSE, check.names = FALSE)
out <- args[[3L]]
dir.create(out, recursive = TRUE, showWarnings = FALSE)
source(file.path(article, "artifacts/no_refit_revision/reproduce/R/environmetrics/no_refit_review_helpers.R"))
truth <- nrf_read_csv(file.path(article, "artifacts/no_refit_revision/results/observations.csv"))
results <- metadata <- list()
for (i in seq_len(nrow(sources))) {
  s <- sources[i, ]; x <- readRDS(s$prediction_path)
  nrf_assert(is.matrix(x) && is.numeric(x) && ncol(x) == 28L && nrow(x) > 1L && all(is.finite(x)), "Invalid corrected Gaussian predictions")
  y <- truth[truth$origin_date == s$origin_date, ]
  nrf_assert(identical(as.integer(y$lead_day), seq_len(28L)), "Verification alignment failed")
  scores <- vapply(seq_len(28L), function(j) nrf_sorted_scores(x[, j], y$observed_log1p_cms[j])$legacy, numeric(1))
  results[[i]] <- data.frame(cutoff_date = s$origin_date, model = s$model_id,
    forecast_date = y$target_date, lead_day = y$lead_day, crps = scores,
    n_samples_nominal = nrow(x), score_method = "quantile_check_loss_sum",
    tau_rule = "k_over_m_plus_1", score_scale = "log_cms_plus1",
    source_class = "corrected_gaussian_refit", source_path = s$prediction_path,
    stringsAsFactors = FALSE)
  metadata[[i]] <- data.frame(cutoff = s$cutoff, model_id = s$model_id,
    source_run_id = s$run_id, n_values_nominal = nrow(x), available_leads = ncol(x),
    minimum_log1p = min(x), maximum_log1p = max(x),
    stringsAsFactors = FALSE)
}
nrf_write_csv(do.call(rbind, results), file.path(out, "gaussian_daily_scores.csv"))
nrf_write_csv(do.call(rbind, metadata), file.path(out, "gaussian_prediction_dimensions.csv"))
