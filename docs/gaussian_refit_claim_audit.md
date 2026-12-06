# Gaussian-dependent manuscript claims

This register covers the active main text and integrated appendices. The importer
revises their Gaussian-dependent content only after the complete replacement is
accepted. Historical copies of old results remain outside the submitted reading
graph.

| Location | Claim or definition | Treatment |
|---|---|---|
| Abstract | exAL-M-T1 versus climatology and its interval coverage | Unchanged: all underlying non-Gaussian values must reproduce exactly. No Gaussian ranking appears here. |
| Computation and appendix | Gaussian inference | Distinguish conjugate normal--inverse-gamma filtering and integrated Student-t prediction for U-T1 from Gaussian state recursions within variational variance updates for M variants. |
| Model comparisons | Nine likelihood/configuration combinations | Define U as gauge-only historical observations and M as also including retrospective channels. U forecasts propagate gauge states with supplied covariates; M forecasts also condition on issued product members. The normal likelihood does not imply a normal integrated univariate predictive distribution. |
| Evaluation methods and sensitivity-table caption | Numbers of predictive values | Derive Gaussian counts from the actual accepted matrices, retaining 2,000 quantile-synthesis draws and original physical ensembles. |
| Distributional results | Lowest scores among nine Bayesian variants and raw products | Calculate minima over exactly that comparison group, separately for every origin and horizon. |
| Distributional results | N-M-T1 versus N-M-T0 | Calculate the number of improvements from the new scores over each horizon; retain no assumed direction. |
| Distributional results | Eight-day winning methods | Recalculate every method/origin group including Gaussian methods. |
| Exact-score discussion | Same ordering and larger Gaussian representation adjustment | Remove the fixed Gaussian-dependent ordering/size assertions; report the two score calculations without assuming unchanged rankings. |
| Discharge-score discussion | Extreme N-M-T1 scores | Remove the old Gaussian-specific assertion; retain the general interpretation of predictive-tail influence. |
| Discussion | Lowest score among nine Bayesian variants | Count only Bayesian methods, excluding raw products. This is a different group from the results comparison above. |
| Discussion | Raw NWS winter performance | State its comparison with exAL-M-T1 explicitly and derive the applicable origin names, avoiding a claim that NWS beats new Gaussian variants. |
| Discussion | Aggregate discharge-scale advantage | Name raw GloFAS and EMOS as the comparators; do not imply an unverified advantage over new Gaussian fits. |
| Quantile and component results | AL/exAL check losses, coverage, component findings and coefficient interpretation | Unchanged: these have no Gaussian predictions or fitted Gaussian coefficients. |
| Submitted figures | Reference exAL, quantile reliability, external products and historical components | No Gaussian predictive layers occur in the submitted figures; exact submitted-figure hashes must be preserved. |

The public general-refresh, HE2-manifest-refresh, generated-table and selected
exAL refresh entrypoints recognize `config/publication_authority.json`. They
validate current sources, rebuild current compact tables and verify frozen
figures instead of copying old workflow manifests over protected archives. The
old no-refit and comment-2 commands remain historical-bundle reproductions; their
source code and sealed evidence are unchanged.

The observation-source wording follows the selected implementations. The
Gaussian univariate forecast propagates the terminal conjugate filter through
future state transitions (`R/unified/families/ndlm_univar/03_filter_forecast_fit.R`,
lines 284--328). Its external forecast values enter diagnostic error summaries,
not forecast-state updates. The selected AL/exAL univariate legacy post route
likewise propagates terminal gauge states with covariate-dependent transitions
(`R/environmetrics/30_univariate_and_misc.R`, lines 658--670); a constructed
source-mean object does not establish conditioning on those means. The canonical
univariate theory excludes ensemble and discrepancy observation channels
(`/data/muscat_data/jaguir26/univ-exDQLM---Ensemble/main.tex`, lines 34--36).
These are definition clarifications; no prediction or score is changed.
