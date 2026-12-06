# Gaussian full-history replacement

The replacement covers N-U-T1, N-M-T0 and N-M-T1 at the five existing article
origins. The observation and product inputs retain the per-origin quantile-model
contract, beginning May 29, 1987. The 2010 subset used for the implementation
audit is not the publication fitting dataset.

The work is prepared on `audit/gaussian-article-refit-20261205`, in an isolated
article worktree. The existing article remains unchanged until the entire
15-fit campaign and the article checks pass.

## Scientific authority and preservation

The old `comment2_revision`, `no_refit_revision` and `he2_publication_freeze`
bundles remain immutable evidence for the previous article results. They must
not be relabelled as corrected fits. The import creates a new portable bundle
at `artifacts/gaussian_refit_revision`, including a complete 45-row publication
manifest with precisely 15 Gaussian replacements. The other 30 Bayesian
manifest rows and every non-Gaussian numerical row remain unchanged.

`config/publication_authority.json` explicitly redirects the current compact
tables to the new merged comparisons and diagnostic summaries. It binds the
validated bundle by SHA256. The generator checks the complete scientific keys,
case counts, summary identities, skill denominators, interval partitions and
input hashes before rendering. Genuine score ties remain bolded consistently.

## Required campaign products

Each run must provide:

- `resolved_config.yaml` and `run_manifest.yaml`, with preparation, fitting,
  post-processing, validation and reporting marked passed;
- `post/cache/y_reps_ndlm_log1p.rds`, containing finite observation predictive
  draws in rows and the 28 consecutive verified forecast days in columns;
- `post/outputs/<run_id>/tables/crps_forecast_per_time.csv`;
- explicit prediction metadata, numerical acceptance and the common-input
  equivalence evidence recorded by the workflow campaign;
- `control/portable_forecasts/status.json` confirming all fifteen minimal
  forecast distributions were exported and independently regenerated the actual
  retained prediction matrices exactly, in a fresh process without loading a
  full fit. This verification precedes full-fit archival; the minimal
  distributions, metadata and frozen prediction helper are copied into the new
  article bundle during import.

The article importer independently recalculates the original quantile-grid
score from the saved predictions and checks the production score for each
Gaussian forecast day. It then executes the previously verified portable pure
scoring code with the corrected Gaussian matrices and unchanged quantile/raw/
external predictions. This recomputes both score scales, exact empirical scores,
quantile events, predictive intervals, calibration and pooled summaries without
fitting models or generating draws. Draw counts come from actual saved matrices.

Every non-Gaussian scientific cell must reproduce exactly. The independent
replay is also checked against the production Gaussian scores. Source prediction
hashes are checked again after derivation.

The retained minimal distributions preserve Student-t location, scale and
degrees of freedom for N-U-T1, and forecast state moments, full gauge loadings
and variational observation-variance factors for the multivariate models.
`scripts/verify_gaussian_portable_forecasts.R` repeats exact cache regeneration
using paths entirely inside the article bundle. It does not change the draws
used for scientific scores. Historical state arrays and full fits are excluded
from the synchronized article; verified full-fit archive copies and originals
remain in runtime storage.

Both the standalone importer and durable follow-up require all fifteen frozen-
model and actual-cache Monte Carlo checks to be complete and stable. Completion
alone is insufficient: primary score changes must be at most one percent, and
the actual production seeds, cache hashes, fit hashes, verification dates and
independent larger-sample streams must agree with the accepted records. The
actual NU production seed is retained separately from the fixed seed 777 used
for the independent 4,096-draw diagnostic stream.

The new bundle retains the complete small Monte Carlo JSON reports, actual-cache
analysis, frozen scoring source, runtime analysis source and exact verification
truth, with SHA256 links. The ordinary `--check` validates these gates entirely
from retained article files. Bundle-local R replay additionally regenerates all
reported 4,096-, 8,192- and optional 16,384-draw diagnostic streams from the
minimal distributions and verifies their scores on both scales, without loading
full fits or changing publication caches. The discharge transformation is the
same untruncated `expm1` used for the article scores.

## Import and verification

Run from the isolated article worktree after the workflow acceptance gate passes:

```sh
python3 scripts/promote_gaussian_refits.py \
  --campaign-root /data/muscat_data/jaguir26/project1_ucsc_phd_runtime/multimodel_v8_he2_gaussian_correctness_refit_20261205_r01
python3 scripts/promote_gaussian_refits.py --check
python3 scripts/compact_publication.py --check
python3 -m unittest discover -s tests -q
```

The import is intentionally single-use in a clean article worktree. Failed or
changed campaigns should use a fresh staged worktree; old scientific authority
is never overwritten in place. A full importer rehearsal with archived matrices
as explicitly labelled plumbing fixtures verifies the import route without
claiming to replace any production fit.

After review of the imported results, `--refresh-claims` regenerates the
data-derived comparisons from retained scientific inputs and the preserved
pre-import article. It records the prior text and numerical-claim summary,
updates the retained generator snapshot and revised article, and renews the
bundle hashes together. This operation changes no predictions or numerical
tables. A final test suite and compilation must follow any such prose refresh.

## Article changes

All six Gaussian-dependent compact displays are regenerated: aggregate CRPS and
skill, interval assessment, origin-specific CRPS, exact empirical-score
sensitivity, discharge-scale scores, and origin-specific coverage. Other compact
tables retain their numerical content. Gaussian representation-size statements
use recorded counts. Comparison and discussion text is derived from the actual
new rankings rather than assuming a particular model wins.

The univariate Gaussian computation is described as conjugate filtering with
Student-t observation prediction. The multivariate Gaussian variants use
Gaussian state recursions within variational variance updates.

The submitted figures use the exAL reference, quantile competitors or external
references; no submitted figure has Gaussian predictive layers. Their inputs and
rendered figures therefore remain unchanged. New Gaussian diagnostic figures
remain available in the workflow campaign. Predictive-synthesis figure checks
verify that the existing reference figures retain their numerical layers.

## Release and rollback

After reviewing the new scientific comparisons, compile the article, verify
labels and citations, inspect the generated score/interval tables and check the
unchanged figure hashes. Fetch remote history, merge any genuine Overleaf edits,
run `scripts/check_overleaf_sync.py`, then merge and push the reviewed article
branch. The old article commit, old authority bundles and workflow run roots are
retained for rollback. No old full fit or result is deleted to enable a rerun.
