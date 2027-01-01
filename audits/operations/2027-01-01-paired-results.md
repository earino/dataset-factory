# Five-source private comparison results

## Decisions recorded before reveal

Under the [frozen rule](2027-01-01-paired.md), both cases count as useful
for retrospective research only. Scout supplied blinded summaries over
Telegram. I assessed those summaries without rerunning the builds. Scout
reported 46 passing checks under 1.6.2 for each package, matching qualification,
manifest and receipt identities, matching declared and runner inputs, source
records, reproduction code and validation baselines. Both use a current snapshot.
Neither demonstrates historical field or training label availability.

- A, Austin (a8109b9c), useful for comparing complaint backlog risk at intake.
  Six inputs include a categorical description. The cohort includes open cases.
  Train on 2024, validate on 2025 and test on January through September 2026.
  All rows had 90 days of follow-up by extraction. The target measures absence
  of recorded closure by day 90. Missing closure dates in 1,324 rows could
  include reporting gaps. Adjacent splits do not ensure all labels were
  available at the start of the next period.
- B, Vancouver (207317df), useful for studying subsequent permit issuance.
  Eight inputs, documented export and schema. The outcome requires a later
  new-building permit within 365 days at the same normalized street address.
  Inclusion does not require that event. Train on 2017–20, validate on 2022
  and test on 2024 with intervening years for outcome observation and follow-up
  through 2025. Address matches can be wrong and repeated addresses correlate.
  The validation model lost to the constant prior on probability accuracy.
  That limits its use for decisions. It does not invalidate the research task.

## Results after reveal

Scout reported these totals from the private ledger on 2027-01-01.
Driver bf40a03 passed [CI](https://github.com/earino/dataset-factory/actions/runs/53150090552).
The comparison includes all deferred cases and retries.

| Measure | Previous 38f650f | Simplified 5e2de18 |
|---|---:|---:|
| Useful packages / sources | 0/5 | 2/5 |
| Successful first builds / cases reaching build | 0/2 | 1/3 |
| Attempts across all operations | 11 | 18 |
| Build attempts | 6 | 7 |
| Worker jobs | 5 | 7 |
| Recorded model calls | 88 | 128 |
| Recorded input + output tokens | 855,855 | 1,461,549 |
| Missing usage records reported | 0 | 0 |
| Sum of elapsed case seconds | 4,136 | 7,035 |
| Worker seconds | 911 | 1,329 |
| Estimated worker charge | €0.2934 | €0.4107 |
| Tokens per useful package | undefined | 730,774.5 |
| Worker seconds per useful package | undefined | 664.5 |
| Estimated worker charge per useful package | undefined | €0.20535 |

Worker estimates exclude model costs. No subscription price was inferred.
Both private staging releases came from 5e2de18. Austin was release 506657057
(v-239c6a554d7df9aa) and Vancouver was 506571303 (v-c72fda60ce9050fc).

| Source | Previous result | Simplified result | Simplified tokens | Elapsed seconds |
|---|---|---|---:|---:|
| Cambridge | Discovery stopped on unclear rights | Discovery stopped on rights and metadata | 67,114 | 338 |
| Vancouver | Build lacked declared prediction time | Qualification failure, then TypeError, then staged on build 3 | 334,492 | 1,756 |
| San Francisco | Discovery sample had 8 positives against minimum 20 | Discovery could not match the terms quote | 382,968 | 1,881 |
| Austin | Discovery could not find declared target column | Staged on build 1 | 281,371 | 1,400 |
| Boston | Build assertion failed | Two terms evidence errors followed by HTTP error at build | 395,604 | 1,660 |

## Decision

Keep the simpler version for private work. It produced more usable packages
here but used 71% more tokens and 70% more elapsed time. The previous version
often stopped earlier. Five municipal pairs with independent task choices
cannot establish the cause or a production success rate. There is no old
package to compare for quality or cost per useful output.

San Francisco and Boston together consumed 778,572 tokens (53% of the new
total) and 3,541 seconds. Inspect their saved failures next. Test a targeted
retry that repairs only the terms evidence or download, keeping valid work.
Keep rights verification, leakage checks and chronological split checks.
A blanket one-build limit would have lost Vancouver.

Scout confirmed no live provider workers, disabled production tick and
secondary cleanup, and unchanged production configuration and database
hashes. No public release. Keep production paused.
