# The cost-forensics method

A client reports an implausible resource number — "we have petabytes in the
database", "storage doubled last quarter", "the bill says we store 40 TB and
we have 2,000 customers". Never accept the number, and never dismiss it: both
reactions skip the investigation. The number is a *symptom*; the method below
finds the mechanism that produced it, prices the mechanism per unit, and
projects it forward with explicit uncertainty.

The five steps are ordered so that the expensive, access-requiring work
(step 3) happens only for hypotheses that survive the cheap desk work
(steps 1–2).

## Step 1 — Hypothesis enumeration

List **every mechanism** that could plausibly produce the reported number
before touching any system. Run **one analysis (or one subagent) per
candidate mechanism**, so each hypothesis is bounded independently and nobody
anchors on the first plausible story. A single combined "look at the
database" pass reliably converges on whatever it sees first.

Standard mechanism catalog (prune and extend per engagement):

- **Raw row data** — the tables really are that big.
- **Indexes** — index bytes rivaling or exceeding heap bytes.
- **TOAST / large-object columns** — blobs hiding inside "the database".
- **Bloat** — dead tuples awaiting vacuum; size ≠ live data.
- **WAL / replication slots** — retained write-ahead log, stalled slots.
- **Per-tenant duplication** — shared data copied into every tenant.
- **Soft-delete accumulation** — nothing is ever physically deleted.
- **Audit/event logs stored in-db** — append-only tables growing forever.
- **Object storage counted colloquially as "the database"** — files, exports,
  media.
- **Version retention in object storage** — every overwrite keeps the old
  version; N versions ⇒ N× the current size.
- **Backups / snapshots** — retention schedule × full-size copies.
- **Log sinks and analytics copies** — ETL staging, warehouse mirrors.

Each hypothesis gets a one-line statement of *what would have to be true*
for it to explain the number.

## Step 2 — Schema/config math bounding

For each hypothesis, compute a cheap upper bound from schema and
configuration alone — no production access required:

- rows: `estimated_row_width × plausible_row_count` (column types give the
  width; business reality gives the count — 2,000 customers × 10k
  orders each × 2 KB/row is 40 GB, not 40 TB).
- versions: `object_count × avg_object_size × configured_retention`.
- backups: `full_size × backups_per_period × retention_periods`.

**Discard every hypothesis whose upper bound sits orders of magnitude below
the reported number.** Keep the arithmetic in the report — the discarded
bounds are part of the evidence. What survives is the shortlist that step 3
actually measures.

## Step 3 — The bounded-ingest delta protocol

**Measure deltas, not absolutes.** An absolute size on a live system
conflates every mechanism plus all history; it cannot be attributed to
anything. The unit cost of a source is only defensible as a controlled
difference:

1. **Snapshot** the source size (exact bytes, not pretty-printed).
2. Run **ONE bounded, controlled operation**: ingest exactly N units
   (orders, events, assets…) through the **normal write path** — not a bulk
   loader, which skips indexes, triggers, and versioning.
3. **Snapshot** again, with the *same query verbatim*.
4. `bytes_per_unit = (after − before) / N`.

Rules:

- One bounded operation per source per measurement window. Never run two
  experiments concurrently — their deltas contaminate each other.
- **Never attribute from absolute sizes on a live system.** If you cannot
  run a controlled ingest, say so and label everything downstream as an
  estimate, not a measurement.
- Prefer a quiet window. Autovacuum, compaction, and background jobs can
  shrink (or grow) a source between snapshots; if the delta looks implausible
  for N units, re-measure — do not "correct" it by hand.
- Record exactly: **timestamp, the query/command as run, raw output** — for
  every snapshot (templates in
  [measurement-snippets.md](measurement-snippets.md)). Deltas are only
  auditable if both endpoints are.
- Pick N large enough that the delta dwarfs background noise (block
  granularity, metadata pages) and small enough to be safe on the client
  system.

## Step 4 — Extrapolation via cardinality formulas

With bytes-per-unit in hand, project to full scale with an explicit formula —
never a hand-waved multiplier:

```
projected_bytes = Π(dimension cardinalities)          # e.g. tenants × objects/tenant
                  × bytes_per_unit                    # measured in step 3
                  × retention_versions                # from config, verified in step 5
                  × replication_factor                # copies actually stored
projected_bytes(t) = projected_bytes × (1 + growth_rate_per_period) ** t
```

Every input that is not a measurement is a **knob**, and every knob gets a
**sensitivity row**: vary it ±(configured steps) and report the resulting
range. `scripts/cost_model.py` implements exactly this — measurements file
in, `projection.json` + `cost-forensics.md` out, sensitivity table included.
A projection published without its sensitivity range is an opinion.

## Step 5 — Verify where the bytes actually live

Before publishing, check the projection against reality — the reported
number is usually real, just *not where the client thinks it is*. Walk the
checklist:

- [ ] **Database tables** — per-table total sizes, largest first; heap vs
      index vs TOAST split.
- [ ] **Bloat** — dead-tuple counts on the biggest tables.
- [ ] **WAL / replication slots** — retained log bytes.
- [ ] **Object storage, current versions** — per-bucket, per-prefix sizes.
- [ ] **Object storage, NONcurrent versions** — version listings; this is
      the classic hiding place ("petabytes in the database" is very often
      version retention on a bucket).
- [ ] **Backups / snapshots** — count × size × retention window.
- [ ] **Logs and analytics copies** — sinks, warehouse mirrors, ETL staging.
- [ ] **Replicas** — is the replication factor you assumed the one actually
      configured?

The investigation closes when the measured/verified locations sum to
approximately the reported number, and each location has a mechanism and a
unit cost attached.

## Reporting rules

- Label every number **MEASURED** (you can point at a raw snapshot pair) or
  **EXTRAPOLATED** (it came out of a formula). Never mix them in one table
  without the label.
- **Every projection carries its sensitivity range.** Quote
  "9.8 TiB (7.1–13.4 TiB across the sensitivity table)", never "9.8 TiB".
- Keep raw snapshot outputs (timestamp + query + verbatim output) in an
  appendix of the analysis repo; every MEASURED number must trace to one.
- State the growth assumption and horizon next to any forward number.
- If a hypothesis was discarded by bounding (step 2), report the bound — the
  negative result is deliverable evidence too.
