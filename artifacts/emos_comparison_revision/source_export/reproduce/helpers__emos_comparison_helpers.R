# Additive EMOS comparison. Requires the unchanged c2 and nrf numerical helpers.
# The single-product model is nested in the two-product model through zero
# coefficients. Each product contributes its own transformed member moments.

emos_family <- function(issue, product, settings) {
  switch <- if (product == "G") settings$glofas_family_switch else settings$nwm_family_switch
  if (product == "G") ifelse(as.Date(issue) < as.Date(switch), "GloFAS-2.x", "GloFAS-3.x") else
    ifelse(as.Date(issue) < as.Date(switch), "NWM-2.0", "NWM-2.1")
}

emos_validate_features <- function(x, product, settings) {
  if (!"member_count" %in% names(x) && "n_members" %in% names(x)) x$member_count <- x$n_members
  required <- c("issue_date", "target_date", "lead_day", "product_family", "ensemble_mean", "ensemble_variance", "member_count")
  c2_assert(all(required %in% names(x)) && nrow(x) > 0L, "Forecast features lack required columns or rows")
  c2_assert(!anyNA(x[required]) && !anyDuplicated(paste(x$issue_date, x$lead_day)), "Duplicate or missing forecast feature cases")
  c2_assert(all(as.character(as.Date(x$issue_date)) == x$issue_date) &&
    all(as.character(as.Date(x$target_date)) == x$target_date) &&
    all(as.integer(as.Date(x$target_date) - as.Date(x$issue_date)) == x$lead_day), "Feature dates and leads disagree")
  c2_assert(all(x$lead_day %in% seq_len(if (product == "G") 28L else 8L)) &&
    all(x$product_family == emos_family(x$issue_date, product, settings)), "Feature product family or lead is inconsistent")
  c2_assert(all(is.finite(c(x$ensemble_mean, x$ensemble_variance))) && all(x$ensemble_mean >= 0) &&
    all(x$ensemble_variance >= 0) && all(x$member_count == if (product == "G") 51L else 7L), "Invalid forecast ensemble moments")
  x[order(x$issue_date, x$lead_day), required, drop = FALSE]
}

emos_training <- function(history, nwm, glofas, origin, lead, settings, multimodel = FALSE) {
  c2_assert(!anyDuplicated(history$date) && all(as.Date(history$date) <= as.Date(origin)), "Training history has duplicate or future outcomes")
  eligible <- function(x, product) x[x$lead_day == lead & x$issue_date < origin &
    as.Date(x$issue_date) >= as.Date(origin) - settings$training_issue_days &
    x$target_date <= origin & x$product_family == emos_family(origin, product, settings), , drop = FALSE]
  n <- eligible(nwm, "N")
  names(n)[names(n) %in% c("product_family", "ensemble_mean", "ensemble_variance", "member_count")] <-
    c("nwm_family", "m_N", "v_N", "n_N")
  if (multimodel) {
    g <- eligible(glofas, "G")
    names(g)[names(g) %in% c("product_family", "ensemble_mean", "ensemble_variance", "member_count")] <-
      c("glofas_family", "m_G", "v_G", "n_G")
    n <- merge(n, g, by = c("issue_date", "target_date", "lead_day"), all = FALSE, sort = TRUE)
  }
  n$observed <- history$Y[match(n$target_date, history$date)]
  c2_assert(nrow(n) >= settings$minimum_cases_per_lead && all(is.finite(n$observed)) && all(n$observed >= 0),
    "Too few mature version-compatible EMOS training cases or missing gauge outcomes")
  c2_assert(!anyDuplicated(paste(n$issue_date, n$lead_day)), "Repeated EMOS training pair")
  n$pair_id <- paste0(gsub("-", "", n$issue_date), "__", sprintf("%02d", n$lead_day))
  n[order(n$issue_date), , drop = FALSE]
}

emos_design <- function(train, multimodel) {
  products <- if (multimodel) c("G", "N") else "N"
  list(mean = as.matrix(train[paste0("m_", products)]), variance = as.matrix(train[paste0("v_", products)]), products = products)
}

emos_parameters <- function(theta, means, variances) {
  p <- ncol(means)
  list(mu = as.vector(theta[[1L]] + means %*% theta[seq.int(2L, p + 1L)]),
       sigma = sqrt(exp(theta[[p + 2L]]) + as.vector(variances %*% theta[seq.int(p + 3L, 2L * p + 2L)])))
}

emos_fit <- function(train, settings, multimodel = FALSE, nested_starts = list()) {
  design <- emos_design(train, multimodel); m <- design$mean; v <- design$variance; y <- train$observed
  p <- ncol(m)
  c2_assert(nrow(train) >= settings$minimum_cases_per_lead && all(is.finite(c(y, m, v))) && all(v >= 0) && all(y >= 0), "Invalid or insufficient EMOS fitting data")
  lower <- c(settings$location_intercept_bounds[[1L]], rep(settings$location_slope_bounds[[1L]], p),
    settings$log_variance_intercept_bounds[[1L]], rep(settings$variance_slope_bounds[[1L]], p))
  upper <- c(settings$location_intercept_bounds[[2L]], rep(settings$location_slope_bounds[[2L]], p),
    settings$log_variance_intercept_bounds[[2L]], rep(settings$variance_slope_bounds[[2L]], p))
  parameter_names <- c("a", paste0("b_", design$products), "log_c", paste0("d_", design$products))
  objective <- function(theta) {
    pars <- emos_parameters(theta, m, v)
    value <- suppressWarnings(c2_tn_crps(y, pars$mu, pars$sigma))
    if (!c2_valid_training_scores(value, length(y))) return(1e10)
    mean(pmax(0, value))
  }
  bounded_ols <- function(columns) {
    coef <- stats::lm.fit(cbind(1, m[, columns, drop = FALSE]), y)$coefficients
    if (any(!is.finite(coef))) coef <- c(mean(y), rep(0, length(columns)))
    slopes <- rep(0, p); slopes[columns] <- pmax(0, pmin(upper[1L + columns], coef[-1L]))
    a <- max(lower[[1L]], min(upper[[1L]], coef[[1L]]))
    variance <- max(mean((y - a - as.vector(m %*% slopes))^2), 1e-4)
    c(a, slopes, log(variance), rep(0, p))
  }
  joint <- bounded_ols(seq_len(p)); half <- joint
  half[[p + 2L]] <- half[[p + 2L]] - log(2); half[seq.int(p + 3L, 2L * p + 2L)] <- .5
  starts <- list(joint_OLS = joint, joint_positive_spread = half)
  for (j in seq_len(p)) starts[[paste0("single_", design$products[[j]], "_OLS")]] <- bounded_ols(j)
  starts$intercept_only <- c(mean(y), rep(0, p), log(max(stats::var(y), 1e-4)), rep(0, p))
  starts$equal_location <- c(0, rep(1 / p, p), log(max(stats::var(y - rowMeans(m)), 1e-4)), rep(1 / p, p))
  for (name in names(nested_starts)) {
    c2_assert(length(nested_starts[[name]]) == length(joint) && all(is.finite(nested_starts[[name]])), "Invalid nested EMOS start")
    starts[[name]] <- nested_starts[[name]]
  }
  residual_variance <- exp(joint[[p + 2L]])
  spread_scale <- pmax(1, pmin(1e5, residual_variance / pmax(colMeans(v), 1e-10)))
  parscale <- c(rep(1, p + 2L), spread_scale)
  fits <- vector("list", length(starts)); rows <- vector("list", length(starts))
  for (i in seq_along(starts)) {
    initial <- pmax(lower, pmin(upper, starts[[i]])); initial_score <- objective(initial)
    fit <- tryCatch(stats::optim(initial, objective, method = "L-BFGS-B", lower = lower, upper = upper,
      control = list(maxit = settings$optimizer_maxit, factr = 1e5, pgtol = 1e-8,
        ndeps = rep(1e-5, length(initial)), parscale = parscale)), error = function(e) NULL)
    fits[[i]] <- fit
    rows[[i]] <- data.frame(start = i, start_name = names(starts)[[i]], initial_objective = initial_score,
      converged = !is.null(fit) && fit$convergence == 0L,
      convergence_code = if (is.null(fit)) 999L else fit$convergence,
      objective = if (is.null(fit)) NA_real_ else fit$value,
      message = if (is.null(fit)) "optimizer error" else if (is.null(fit$message)) "" else fit$message)
  }
  attempts <- do.call(rbind, rows)
  eligible <- which(attempts$converged & is.finite(attempts$objective) & attempts$objective < 1e9)
  c2_assert(length(eligible) > 0L, "No converged EMOS multistart fit")
  selected <- eligible[[which.min(attempts$objective[eligible])]]; theta <- fits[[selected]]$par
  gradient <- vapply(seq_along(theta), function(j) {
    step <- 1e-5 * max(1, abs(theta[[j]])); plus <- minus <- theta
    plus[[j]] <- min(upper[[j]], theta[[j]] + step); minus[[j]] <- max(lower[[j]], theta[[j]] - step)
    (objective(plus) - objective(minus)) / (plus[[j]] - minus[[j]])
  }, numeric(1))
  lower_active <- abs(theta - lower) < 1e-5; upper_active <- abs(theta - upper) < 1e-5
  projected <- gradient; projected[lower_active & gradient > 0 | upper_active & gradient < 0] <- 0
  scaled <- max(abs(projected * parscale))
  c2_assert(scaled <= settings$projected_gradient_tolerance, sprintf("EMOS projected gradient %.6g exceeds tolerance", scaled))
  c2_assert(!any(upper_active) && !lower_active[[1L]] && !lower_active[[p + 2L]], "EMOS artificial safety bound is active")
  # A converged solution must be at least as good as every feasible starting
  # model, including retained single-product parameter seeds.
  c2_assert(objective(theta) <= min(attempts$initial_objective) + 1e-7, "EMOS solution is worse than a feasible initial distribution")
  attempts$selected <- seq_len(nrow(attempts)) == selected
  names(theta) <- parameter_names
  list(theta = theta, objective = objective(theta), attempts = attempts, selected_start = selected,
    projected_gradient = scaled, projected_gradient_raw = max(abs(projected)),
    active_bounds = paste(parameter_names[lower_active | upper_active], collapse = "|"),
    design_rank = qr(cbind(1, m))$rank, design_columns = p + 1L, parscale = parscale)
}

emos_nested_start <- function(theta, product) {
  c(theta[[1L]], if (product == "G") theta[[2L]] else 0,
    if (product == "N") theta[[2L]] else 0, theta[[3L]],
    if (product == "G") theta[[4L]] else 0, if (product == "N") theta[[4L]] else 0)
}

emos_cases <- function(model, origin, values, truth, settings) {
  dates <- as.character(as.Date(origin) + seq_len(settings$horizon_days))
  obs <- truth[match(dates, truth$date), , drop = FALSE]
  c2_assert(identical(as.character(obs$date), dates) && all(is.finite(c(obs$Y, obs$discharge_cms))), "Missing verification values")
  c2_assert(all(is.finite(values)) && all(values >= 0) && identical(dim(values), c(2000L, 8L)) &&
    all(apply(values, 2L, function(x) all(diff(x) >= 0))), "Invalid EMOS inverse-CDF grid")
  id <- paste0(gsub("-", "", origin), "__", model)
  cases <- data.frame(representation_id = id, model_id = model, origin_date = origin,
    observation_case_id = paste0(gsub("-", "", origin), "_", sprintf("%02d", seq_len(8))),
    lead_day = seq_len(8), target_date = dates, n_values_nominal = 2000L,
    n_values_finite = 2000L, availability_status = "AVAILABLE", stringsAsFactors = FALSE)
  quantiles <- t(apply(values, 2L, stats::quantile, probs = settings$target_probabilities, type = 1L, names = FALSE))
  interval <- t(apply(values, 2L, stats::quantile, probs = c(.025, .975), type = 1L, names = FALSE))
  score_rows <- quantile_rows <- interval_rows <- list()
  for (scale in c("log1p_cms", "discharge_cms")) {
    raw <- scale == "discharge_cms"; mat <- if (raw) nrf_inverse(values) else values
    y <- if (raw) obs$discharge_cms else obs$Y
    q <- if (raw) nrf_inverse(quantiles) else quantiles
    iq <- if (raw) nrf_inverse(interval) else interval
    qdef <- if (raw) "inverse_of_empirical_inverse_type1" else "empirical_inverse_type1"
    idef <- if (raw) "inverse_of_log_empirical_inverse_type1_95" else "empirical_inverse_type1_95"
    sc <- lapply(seq_len(8), function(j) nrf_sorted_scores(mat[, j], y[[j]], FALSE))
    score_rows[[scale]] <- data.frame(cases, score_scale = scale,
      original_grid_formula_score = vapply(sc, `[[`, numeric(1), "legacy"), is_original_published_score = FALSE,
      exact_ecdf_crps = vapply(sc, `[[`, numeric(1), "ecdf"), iid_adjusted_crps = NA_real_,
      adjustment_status = "not_applicable_deterministic_grid", median_absolute_error = abs(y - q[, 4L]),
      predictive_mean = colMeans(mat), observed = y, source_id = id, representation_kind = "deterministic_quantile_grid", median_definition = qdef)
    for (k in seq_along(settings$target_probabilities)) {
      tau <- settings$target_probabilities[[k]]; events <- nrf_quantile_events(obs$Y, quantiles[, k])
      quantile_rows[[length(quantile_rows) + 1L]] <- data.frame(cases, score_scale = scale, tau = tau,
        quantile_value = q[, k], quantile_definition = qdef, quantile_source = "saved_prediction_matrix", events,
        check_loss = (y - q[, k]) * (tau - as.numeric(y < q[, k])), event_scale = "log1p_cms")
    }
    events <- nrf_interval_events(y, iq[, 1L], iq[, 2L]); log_events <- nrf_interval_events(obs$Y, interval[, 1L], interval[, 2L])
    events[, c("lower_miss", "inside", "upper_miss")] <- log_events[, c("lower_miss", "inside", "upper_miss")]
    interval_rows[[scale]] <- data.frame(cases, score_scale = scale, nominal_coverage = .95,
      lower_probability = .025, upper_probability = .975, lower = iq[, 1L], upper = iq[, 2L],
      interval_definition = idef, events, event_scale = "log1p_cms")
  }
  list(forecast_cases = cases, scores_per_case = nrf_bind(score_rows), quantiles_per_case = nrf_bind(quantile_rows),
       intervals_per_case = nrf_bind(interval_rows))
}
