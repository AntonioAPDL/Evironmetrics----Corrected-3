#!/usr/bin/env Rscript
args <- commandArgs(trailingOnly=TRUE)
if(length(args)!=4L) stop("Expected repo_root campaign_json MC_json output_json")
repo <- normalizePath(args[[1]],mustWork=TRUE)
source(file.path(repo,"R/environmetrics/02_helpers_core.R"))
Sys.unsetenv(c("UNIFIED_NDLM_FORECAST_DRAWS","UNIFIED_NDLM_FORECAST_RESAMPLE","UNIFIED_NDLM_FORECAST_SEED"))
for(ex in parse(file.path(repo,"scripts/check_gaussian_refit_monte_carlo.R"))) {
 if(is.call(ex)&&identical(ex[[1]],as.name("<-"))&&is.symbol(ex[[2]])&&as.character(ex[[2]]) %in% c("mc_scores","mc_empirical_crps","mc_relative_changes")) eval(ex)
}
campaign <- jsonlite::read_json(args[[2]],simplifyVector=FALSE)
mc <- jsonlite::read_json(args[[3]],simplifyVector=FALSE)
truth <- read.csv(campaign$verification_truth$copied_path,check.names=FALSE)
truth$date <- as.Date(truth$date)
sha <- function(path) strsplit(system2("sha256sum",shQuote(path),stdout=TRUE)," ",fixed=TRUE)[[1]][[1]]
records <- list()
for(rid in names(mc$cases)) tryCatch({
 m <- mc$cases[[rid]]
 if(!isTRUE(m$computation_completed)) stop("Preceding Monte Carlo computation did not complete")
 case <- Filter(function(x) identical(x$run_id,rid),campaign$cases)[[1]]
 cfg <- yaml::read_yaml(file.path(case$run_root,"resolved_config.yaml"))
 cache <- file.path(case$run_root,"post/cache/y_reps_ndlm_log1p.rds")
 before <- sha(cache);pred <- readRDS(cache)
 stopifnot(identical(dim(pred),c(4096L,28L)),all(is.finite(pred)))
 uni <- identical(case$family,"ndlm_univar_keep")
 suffix <- if(uni) "50_NDLM_univar_synth_DISC" else "50_NDLM_synth_DISC"
 fit_path <- file.path(case$run_root,"fit",case$model_key,"outputs",paste0("DISC_variables_",suffix,".RData"))
 fit_before <- sha(fit_path);env <- new.env(parent=emptyenv());load(fit_path,envir=env)
 theta <- get(paste0("new.theta.out_",suffix),env,inherits=FALSE)
 regenerated <- post_ndlm_fitted_predictive_draws(theta,n_samp=4096L,resample=TRUE,
   seed=as.integer(cfg$post$ndlm_forecast_seed),family=if(uni) "univariate" else "multivariate")$predictive_log1p
 stopifnot(identical(pred,regenerated))
 dates <- seq(as.Date(case$expected_end)+1L,by="day",length.out=28L)
 ix <- match(dates,truth$date);stopifnot(!anyNA(ix))
 y <- truth$discharge_cms[ix]
 score_matrix <- function(x) rbind(transform(mc_scores(log1p(y),x,paste0(rid,".actual.log1p"))$summary,score_scale="log1p_cms"),
    transform(mc_scores(y,expm1(x),paste0(rid,".actual.cms"))$summary,score_scale="raw_cms"))
 actual <- score_matrix(pred);actual$n_draws <- 4096L;actual$seed <- cfg$post$ndlm_forecast_seed
 get_summary <- function(sample) as.data.frame(do.call(rbind,lapply(sample$summary,function(z) as.data.frame(z,stringsAsFactors=FALSE))),stringsAsFactors=FALSE)
 larger <- get_summary(m$samples$larger)
 first <- mc_relative_changes(actual,larger)
 comparisons <- list(actual4096_vs_8192=first)
 additional <- NULL
 if(!is.null(m$samples$largest)) {
   largest <- get_summary(m$samples$largest)
   comparisons$actual4096_vs_16384 <- mc_relative_changes(actual,largest)
 } else if(any(first$relative_difference[first$method!="seven_quantile_grid"]>0.01)) {
   x <- post_ndlm_fitted_predictive_draws(theta,n_samp=16384L,resample=TRUE,seed=24691L,
     family=if(uni) "univariate" else "multivariate")$predictive_log1p
   largest <- score_matrix(x);largest$n_draws <- 16384L;largest$seed <- 24691L
   comparisons$actual4096_vs_16384 <- mc_relative_changes(actual,largest)
   comparisons$`8192_vs_16384` <- mc_relative_changes(larger,largest)
   additional <- list(n_draws=16384L,seed=24691L,summary=largest)
 }
 last <- comparisons[[if(!is.null(comparisons$actual4096_vs_16384)) "actual4096_vs_16384" else "actual4096_vs_8192"]]
 stopifnot(identical(before,sha(cache)),identical(fit_before,sha(fit_path)))
 records[[rid]] <- list(completed=TRUE,actual_seed=cfg$post$ndlm_forecast_seed,
   actual_cache_path=cache,actual_cache_sha256=before,exact_regeneration_identical=TRUE,
   fit_sha256=fit_before,actual_summary=actual,comparisons=comparisons,additional_samples=additional,
   actual_primary_change_at_most_one_percent=all(last$relative_difference[last$method!="seven_quantile_grid"]<=0.01),
   interpretation="Stability of the actual retained predictive cache against independent larger samples; descriptive, conditional on the fitted model.")
 cat("ACTUAL_CACHE_CHECKED",rid,"seed",cfg$post$ndlm_forecast_seed,"exact_regeneration_identical",TRUE,"\n")
 rm(env,theta,pred,regenerated);gc(verbose=FALSE)
},error=function(e){records[[rid]]<<-list(completed=FALSE,error=conditionMessage(e));cat("FAILED",rid,conditionMessage(e),"\n")})
result <- list(completed=length(records)==length(mc$cases)&&all(vapply(records,function(x)isTRUE(x$completed),logical(1))),
 cases=records,checked_utc=format(Sys.time(),tz="UTC",usetz=TRUE),campaign_sha256=sha(args[[2]]),
 source_mc_sha256=sha(args[[3]]),verification_truth_sha256=sha(campaign$verification_truth$copied_path),
 core_helper_sha256=sha(file.path(repo,"R/environmetrics/02_helpers_core.R")),
 runtime_script_sha256=sha(sub("^--file=","",grep("^--file=",commandArgs(),value=TRUE)[[1]])),
 raw_cms_transform="expm1 without truncation, matching the article score convention",publication_changed=FALSE)
jsonlite::write_json(result,args[[4]],pretty=TRUE,auto_unbox=TRUE,digits=17,null="null",na="null")
