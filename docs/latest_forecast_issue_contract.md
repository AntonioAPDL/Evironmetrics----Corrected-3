# Forecast issue and daily-member definition

The current NWM convention is specified and numerically qualified by
`artifacts/emos_comparison_revision/` and Appendix A of the article. Its archived
seven-member forecasts use the 12 UTC cycle. Labelled lead h groups native
forecast hours in [24h, 24(h+1)) using the origin date as the index. Within each
member, log1p discharge is geometrically averaged; the physical-scale member
value is then exp(y)-1. The six perturbed members' eighth group ends at hour 204
and has partial temporal support. Exact hourly or three-hourly point counts are
retained. All 280 current article values reproduce under this definition.

The owner explicitly chose this matched-input convention for the added NWM and
multimodel EMOS comparisons. All methods use the same NWM member values. The
article does not describe these groups as complete UTC daily means or as an
arithmetic daily average. The future actual-UTC input study is separate.
GloFAS continues to use the daily issue associated with each origin.

The earlier HE-7 note and immutable companion
`artifacts/latest_forecast_issue/latest_forecast_issue_manifest.json` documented
that the historical `weighted_daily` aliases equal the retained member
matrices. That byte-identity evidence remains valid and is preserved. Its
original general description of latest hourly target/member selection is
superseded by the more precise NWM archive qualification above; alias equality
alone did not establish the source-cycle timing or aggregation formula.

See `docs/emos_comparison_revision.txt` for the current authority, source
receipts and portable reproduction commands.
