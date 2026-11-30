# Discovery turn-cap measurement (2026-11-30)

**Question.** The 12-turn discovery cap was an unmeasured default (commit `0219d1a`, 2026-11-08)
that cut off sessions producing complete `ready` JSON. How many turns do discovery sessions
actually need?

**Method.** 50 discovery sessions with the production prompt, model and `web` toolset, run under a
non-binding cap (80 turns / 1800 s), one at a time. Sessions were recorded as measured development
traffic and excluded from the normal weekly ceilings; the window was closed at experiment end.

**Result (49 natural stops, 1 censored).**

| metric | p50 | p90 | p95 | max |
|---|---|---|---|---|
| model turns | 15 | 25 | **31** | 40 |
| wall time (s) | 398 | 679 | 708 | 800 |
| tool messages | 25 | — | 48 | 57 |
| tokens | 256,548 | — | 382,967 | — |

Median 15 turns; **36 of 49 sessions needed more than 12 turns**, which is exactly the loss the old
cap caused. Turn histogram: {"7": 5, "10": 3, "11": 2, "12": 4, "13": 4, "14": 3, "15": 8, "16": 1, "17": 1, "18": 3, "19": 4, "21": 1, "22": 1, "23": 1, "24": 2, "25": 2, "27": 1, "31": 2, "40": 1}.

**Decision.** `research_turns` 36, `task_seconds` 900 (commits `529d94b`, `6f12e51`). The rare
>36-turn session remains a candidate for the "accept complete ready JSON at the cap" code fix.

**Harvest.** The probe outputs were kept: 39 distinct build-ready candidates added
(`source-000192..000230`), 22 responses skipped as duplicates/invalid. Ledger backups:
`pipeline-before-harvest.sqlite3`, `pipeline-before-harvest2.sqlite3` (scratch).

**Not changed.** Acceptance rules, datasets, published releases and existing candidate states.
