# Tank release rebuild, 1 January 2027

With only the three promised features, validation Brier error was 0.10775.
The original score was 0.11204 on the same 8,107 rows. Lower is better. The
training prior scored 0.13838 in both runs. The extra columns were unnecessary
in this comparison. One validation year (2006) cannot establish a general gain.

## What we tested

Scout fast-forwarded the paused host to [5e2de18](https://github.com/earino/dataset-factory/commit/5e2de189072acbbff2c90531af9b1e1a39abc105)
after [CI](https://github.com/earino/dataset-factory/actions/runs/53142804189).
All 128 runtime checks passed. The private command used the saved source
decision and builder for [v-ce3ea7150377f6a6](https://github.com/earino/factory-lust-release-longterm-status/releases/tag/v-ce3ea7150377f6a6).

```sh
sh scripts/scout-factory private source-000039 tank-20270101
```

This tests a rebuild. It excludes new-source research and builder generation.
The worker fetched the source, performed 47 source checks, ran qualification
1.6.2 and exact-file acceptance, measured public validation, accepted again and
packaged the result. Worker execution took 79.5 seconds. No holdout scoring.

## Evidence

- [Private draft](https://github.com/earino/dataset-factory-staging/releases/tag/untagged-c7c45a8d6a72faf15c2d)
  for job `pv-ada9f979d15e-build-1`. Transport manifest SHA256
  `78ac096020d4b4840f5dad5c9de814c50323596d89a940cb594b31acf1c8b3a3`.
- Private version `v-7c6c158adce6430d`. Artifact digest
  `8d876cb6cb18a703483468efb1856e2ba3efb63816d2da24132a9a4931b68a77`.
  Compared sizes and hashes for all 33 package assets with the transport manifest.
  Checked the full-artifact receipt locally using the small reports and external
  CSV digests. Bulk data stayed off the coordinator.
- All 25 source names and URLs matched. Only the two copies of the publisher's
  documentation changed content. The builder, runner and train, validation and
  holdout CSV digests matched. The splits have 16,192, 8,107 and 13,169 rows.
- The private runner received substance_released, state and report_year as
  features. The remaining columns included later geographic overlays. The old
  score cannot be described as a three-feature baseline. No public files changed.

## Interpretation

This is a retrospective task. Each state recorded open status at a different
snapshot date. Follow-up varies with report year. Do not describe the label as
a fixed number of years to closure. Preserve the input restriction. Compare
future runs on cost per usable task and review defects, including failed builds.
This run cannot estimate first-attempt success on new datasets.

## Decision and cost

Keep this draft private. The semantic review accepted it with seven limitations
and no blocking findings. All 46 qualification checks passed. Yet
`evaluation_contract.selection.kind` says `prediction_time` while its own
evidence says three records lacked known outcomes at the later snapshot and
were excluded. Use `outcome_conditioned` for the next version. Preserve the
frozen release. Ranking changed slightly in the other direction, from 0.81060
to 0.80873 validation AUC. This run supports the simpler input contract,
without establishing that all quality measures improved.

Scout reported one attempt per operation, 339 seconds overall, 235 seconds
of worker lifetime and 77 seconds of model review. The one model call used
28,381 input and 17,371 output tokens. Worker cost was estimated at EUR 0.08.
The model cost was unavailable. The 79.5 seconds of execution are part of
the worker lifetime. Review alone took almost as long as execution. Have the
reviewer focus on whether the question, population and label match the code.
Avoid asking for another explanation of passed mechanical checks.

The collector exited successfully. Scout verified zero live workers, unchanged
production database and configuration hashes, and the disabled scheduler.
The secondary sweep stayed paused and independent GitHub cleanup stayed active.
