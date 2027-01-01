# Private licensing comparison results

## Decision before reveal

Under the [frozen protocol](2027-01-01-licensing.md), neither version
produced a usable dataset. Nine cases deferred. Only Vancouver staged.
Scout supplied the package evidence before revealing assignments or costs.
The known license types made the assignment inferable.

Vancouver asked whether issuance would take over 180 days from permit number
creation. The package passed gate 1.6.2 and included source records,
reproduction files and a baseline. The 14 declared columns matched the
runner inputs. The chronological splits had 180-day gaps.

I excluded this task because log_projectvalue and projectvalue_is_zero
use an amount documented at issuance. The package assumes it was available
at intake. The population text also denies outcome-based selection while
the contract correctly limits the cohort to eventually issued permits.
An issued-only retrospective study is defensible. Remove the two fields or
prove intake availability, reconcile the population description and repeat
evaluation before relying on this result. The previous trial used a
different Vancouver task.

## Results after reveal

Scout ran [07aa00a](https://github.com/earino/dataset-factory/actions/runs/53185494322)
after CI and verified 128 runtime files. Start 19:10 UTC on 1 January 2027.
The ten cases ran serially. Scout reported the following private ledger totals.

| Measure | Quote checks 5e2de18 | Registry 7bc1619 |
|---|---:|---:|
| Useful / assigned | 0/5 | 0/5 |
| Staged | 1 | 0 |
| First build successes / cases built | 0/4 | 0/2 |
| All operation attempts | 19 | 11 |
| Builds / worker jobs | 11 / 11 | 6 / 6 |
| Model calls | 92 | 60 |
| Tokens | 1,295,035 | 638,059 |
| Missing usage records | 0 | 0 |
| Elapsed seconds | 6,724 | 4,037 |
| Worker seconds | 2,632 | 2,183 |
| Estimated worker charges | €0.6454 | €0.3520 |

No cost per useful package can be calculated for either version. Model costs
are excluded from the worker estimate. All retries and deferrals count.

| Source | Quote checks and tokens | Registry and tokens |
|---|---|---|
| Cambridge | Missing grant, 67,953 | Missing license, 35,703 |
| Vancouver | Staged, 263,150 | Custom city license, 29,526 |
| San Francisco | AttributeError, 249,525 | Cross-row review incomplete, then battery TypeError and missing entity_columns, 195,119 |
| Austin | Battery TypeError, 225,037 | Government-work designation requires review, 45,628 |
| Boston | AssertionError, 489,370 | Two HTTP errors then AssertionError, 332,083 |

I checked the 33 manifest entries against the staging inventory, the qualification
receipt and the runner inputs for private draft 506823515, v-41f8a9bea0de53a9,
artifact e0ce8725. No bulk download or fresh scoring.

## Conclusion

The registry used 51% fewer tokens and 40% less elapsed time. Cambridge,
Vancouver and Austin account for 445,283 of the 656,976 saved tokens.
Austin and Vancouver yielded useful but different tasks in the earlier trial.
The registry excluded both. Five pairs with independent task choices cannot
establish a production gain or attribute all savings to licensing.

Keep production paused. Do not restart the old queue without addressing
missing catalog approvals. Next reproduce the two San Francisco battery
exceptions from saved diagnostics and inspect the Boston HTTP statuses
before paying for another build. Keep the leakage and split checks.

Scout confirmed no live provider workers, disabled production scheduling
and unchanged configuration and production database hashes. No publication.
