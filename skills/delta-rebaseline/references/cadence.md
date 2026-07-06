# Retainer cadence and honest delta interpretation

The point-in-time skills establish a baseline; this skill exists for the
retainer that follows. The concrete question it answers: **did the maturity
investment actually reduce churn-waste — before the client commits a bigger
tranche?**

## Recommended cadence

Align to the ~13-week stabilization window: a source line written today needs
on the order of a quarter before its survival says anything about quality
rather than age.

| cadence | command | cost | what it tells you |
|---|---|---|---|
| weekly | `snapshot --skip-velocity` | seconds (spine only) | activity: new canonical commits, weeks touched, ins/dels drift |
| monthly | `snapshot` (full) | minutes to hours (blame) | provisional DDR / churn-waste movement |
| quarterly | `snapshot` (full) + review | same | decision-grade movement: the oldest post-investment weeks have aged past the stabilization window |

- Weekly spine snapshots are cheap — take them even when nobody will read
  them that week; they date the activity record and keep `delta` granular.
- Run full blame velocity monthly or quarterly. `--repos a,b` limits the
  expensive blame step to a subset (the spine always covers every configured
  repo), so big repos can rotate through a slower blame schedule.
- **DDR movements inside the 13-week window are provisional.** Label them as
  such in anything the client sees.

## Presenting movement honestly

- **Matched-age comparison.** Right-censoring means the newest weeks' DDR
  always reads high — young lines have not had time to die. Compare windows
  of equal age at measurement time: e.g. baseline weeks 1–8 measured when
  they were 13+ weeks old, against post-investment weeks 1–8 measured when
  they were 13+ weeks old. Never compare "all history at snapshot A" against
  "all history at snapshot B" and call the difference an improvement.
- **Never celebrate a DDR uptick driven purely by fresh code.** If the delta
  window added many new weeks, an uptick is mechanically expected. The
  `delta` report's required-caveats block says this; it must survive into any
  copy that reaches the client.
- **Goodhart pairing.** Present waste movement next to volume movement
  (canonical commits, source insertions — both in the delta report). Waste
  dropping while volume collapses is not a win.
- **Same methodology or no delta.** `snapshot` refuses to run when
  engagement.toml changed since the previous snapshot (config-digest check).
  If methodology must change, re-establish a baseline and restart the clock —
  do not `--force` through it for a client-facing number.
- **Same blame_ref policy.** Deltas across different `[canonical].blame_ref`
  values are not comparable; the report records the policy of both snapshots
  and flags a mismatch.

## Wiring to a scheduler

cron (weekly spine-only snapshot; first-Monday full snapshot + delta against
the frozen baseline):

```cron
# Monday 06:10 — cheap spine-only snapshot (date defaults to today and is
# recorded in snapshot.json; pass --date explicitly if you want log-greppable
# paths)
10 6 * * 1  cd /path/to/engagement && python3 /path/to/plugin/skills/delta-rebaseline/scripts/rebaseline.py snapshot --skip-velocity

# First Monday of the month 06:30 — full snapshot, then movement since the
# baseline. (dom AND dow in cron is a union, hence the day-of-month guard.)
30 6 * * 1  [ "$(date +\%d)" -le 7 ] && cd /path/to/engagement && python3 /path/to/plugin/skills/delta-rebaseline/scripts/rebaseline.py snapshot && python3 /path/to/plugin/skills/delta-rebaseline/scripts/rebaseline.py delta --from 2025-01-20 --to latest
```

A scheduled agent works the same way: fetch the repo clones, run `snapshot`,
then `delta --from <baseline-date> --to latest`, and post the generated
`delta-<from>-to-<to>.md` unedited (the caveats block must survive).

Operational notes:

- Fetch every configured clone before `snapshot`; the spine reads
  `origin/<default_branch>`, so a stale fetch silently freezes the numbers.
- A failed config-digest check should page a human, never auto-`--force`.
- `delta --to latest` + an explicit `--from` pinned to the baseline date
  gives "movement since baseline"; `--from` pinned to the previous month
  gives "movement this month". Report both when the retainer reviews.

## The decision hook: pre-commit the evaluation criterion

Before the measurement period starts, write the criterion down with the
client — not after the numbers arrive:

> Proceed with tranche N if churn-waste drops >= X pp over Y weeks on
> matched-age windows (same blame_ref, same engagement.toml digest).

- Pick X from the baseline's noise floor (week-to-week waste variance across
  the baseline period) — movement smaller than the noise is not evidence.
- Pick Y >= the 13-week stabilization window so the compared weeks have aged.
- Record the criterion in the engagement repo next to `rebaseline/`, and let
  the quarterly delta answer it mechanically.
- If the criterion is not met, the honest output is "no" or "not yet
  decidable" — never re-fit the window until it says yes.
