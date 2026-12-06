#!/usr/bin/env Rscript
args <- commandArgs(trailingOnly=TRUE)
if(length(args)!=4L) stop("Expected repo_root campaign_json RUN_ID output_directory")
campaign <- jsonlite::read_json(args[[2]],simplifyVector=FALSE)
case <- Filter(function(x) identical(x$run_id,args[[3]]),campaign$cases)
stopifnot(length(case)==1L);case <- case[[1]]
cfg <- yaml::read_yaml(file.path(case$run_root,"resolved_config.yaml"))
status <- jsonlite::read_json(file.path(dirname(args[[2]]),"status.json"),simplifyVector=FALSE)
stopifnot(identical(status$cases[[case$run_id]]$status,"accepted"))
uni <- identical(case$family,"ndlm_univar_keep")
suffix <- if(uni) "50_NDLM_univar_synth_DISC" else "50_NDLM_synth_DISC"
fit <- file.path(case$run_root,"fit",case$model_key,"outputs",paste0("DISC_variables_",suffix,".RData"))
sha <- function(path) strsplit(system2("sha256sum",shQuote(path),stdout=TRUE)," ",fixed=TRUE)[[1]][[1]]
fit_hash <- sha(fit)
env <- new.env(parent=emptyenv());load(fit,envir=env)
theta <- get(paste0("new.theta.out_",suffix),env,inherits=FALSE)
common <- c("internal_scale","predictive_distribution","forecast_covariance_type","forecast_gauge_loading","forecast_horizon")
fields <- if(uni) common else c(common,"sm_ens","sC_ens","observation_variance")
portable <- theta[fields]
stopifnot(all(vapply(portable,function(x)!is.null(x),logical(1))),identical(portable$internal_scale,"log1p_cms"))
if(uni) stopifnot(identical(portable$predictive_distribution$family,"student_t"),length(portable$predictive_distribution$location)==28L)
if(!uni) stopifnot(identical(portable$forecast_covariance_type,"gaussian_covariance"),
 is.list(portable$observation_variance),"usgs" %in% names(portable$observation_variance$shape),
 all(is.finite(portable$observation_variance$shape)),all(portable$observation_variance$shape>0),
 all(is.finite(portable$observation_variance$rate)),all(portable$observation_variance$rate>0))
portable$portable_distribution_version <- 1L
portable$sample_dependence <- "marginal_per_lead"
portable$forecast_dates <- as.character(seq(as.Date(case$expected_end)+1L,by="day",length.out=28L))
output <- file.path(args[[4]],paste0(case$run_id,".rds"))
metadata <- file.path(args[[4]],paste0(case$run_id,".json"))
if(file.exists(output)||file.exists(metadata)) stop("Existing portable evidence is preserved: ",output)
saveRDS(portable,output,compress="gzip",version=3)
stopifnot(identical(fit_hash,sha(fit)))
cache <- file.path(case$run_root,"post/cache/y_reps_ndlm_log1p.rds")
result <- list(schema_version=1L,run_id=case$run_id,family=case$family,cutoff=case$cutoff,
 portable_path=output,portable_sha256=sha(output),portable_bytes=file.info(output)$size,
 object_fields=names(portable),internal_scale=portable$internal_scale,
 forecast_covariance_type=portable$forecast_covariance_type,sample_dependence="marginal_per_lead",
 forecast_dates=portable$forecast_dates,source_fit_path=fit,source_fit_sha256=fit_hash,
 actual_cache_path=cache,actual_cache_sha256=sha(cache),production_seed=cfg$post$ndlm_forecast_seed,
 production_draws=cfg$post$ndlm_forecast_draws,historical_arrays_included=FALSE,
 verification_status="pending_fresh_process_regeneration",exported_utc=format(Sys.time(),tz="UTC",usetz=TRUE),
 export_script_sha256=sha(sub("^--file=","",grep("^--file=",commandArgs(),value=TRUE)[[1]])))
jsonlite::write_json(result,metadata,pretty=TRUE,auto_unbox=TRUE,digits=17,null="null")
cat("EXPORTED",case$run_id,"bytes",file.info(output)$size,"\n")
