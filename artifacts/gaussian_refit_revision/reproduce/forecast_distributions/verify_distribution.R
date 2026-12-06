#!/usr/bin/env Rscript
args <- commandArgs(trailingOnly=TRUE)
if(length(args)!=2L) stop("Expected repo_root portable_metadata_json")
repo <- normalizePath(args[[1]],mustWork=TRUE)
source(file.path(repo,"R/environmetrics/02_helpers_core.R"))
Sys.unsetenv(c("UNIFIED_NDLM_FORECAST_DRAWS","UNIFIED_NDLM_FORECAST_RESAMPLE","UNIFIED_NDLM_FORECAST_SEED"))
sha <- function(path) strsplit(system2("sha256sum",shQuote(path),stdout=TRUE)," ",fixed=TRUE)[[1]][[1]]
meta <- jsonlite::read_json(args[[2]],simplifyVector=FALSE)
stopifnot(identical(sha(meta$portable_path),meta$portable_sha256),identical(sha(meta$actual_cache_path),meta$actual_cache_sha256))
# This process intentionally does not read or load the source full fit.
portable <- readRDS(meta$portable_path)
stopifnot(!any(c("sm","sC","exps","exps2","vars","forecast_mean_draws_loglog1p","predictive_draws_loglog1p") %in% names(portable)))
actual <- readRDS(meta$actual_cache_path)
uni <- identical(meta$family,"ndlm_univar_keep")
prediction <- post_ndlm_fitted_predictive_draws(portable,n_samp=as.integer(meta$production_draws),
 resample=TRUE,seed=as.integer(meta$production_seed),family=if(uni) "univariate" else "multivariate",
 context=paste0("portable.",meta$run_id))
stopifnot(identical(dim(actual),c(4096L,28L)),identical(prediction$predictive_log1p,actual))
stopifnot(identical(sha(meta$portable_path),meta$portable_sha256),identical(sha(meta$actual_cache_path),meta$actual_cache_sha256))
meta$verification_status <- "passed"
meta$exact_production_cache_regeneration_identical <- TRUE
meta$full_fit_loaded_for_regeneration <- FALSE
meta$verification_process_id <- Sys.getpid()
meta$verified_utc <- format(Sys.time(),tz="UTC",usetz=TRUE)
meta$verification_script_sha256 <- sha(sub("^--file=","",grep("^--file=",commandArgs(),value=TRUE)[[1]]))
meta$core_helper_sha256 <- sha(file.path(repo,"R/environmetrics/02_helpers_core.R"))
meta$prediction_method <- prediction$predictive_method
meta$forecast_draw_control <- prediction$forecast_draw_control
meta$interpretation <- "Portable marginal forecast distributions regenerate the retained predictive cache exactly; no joint trajectory claim."
jsonlite::write_json(meta,args[[2]],pretty=TRUE,auto_unbox=TRUE,digits=17,null="null")
cat("VERIFIED_WITHOUT_FULL_FIT",meta$run_id,"exact_cache_identity",TRUE,"\n")
