# Measurement snippets — read-only sizing queries

Copy-paste snippets for the snapshot steps of the bounded-ingest delta
protocol ([method.md](method.md), step 3). All snippets are **read-only**.
Replace `<placeholders>` before running. Always record exact byte counts —
pretty-printed sizes round away the delta you are trying to measure.

Every snapshot gets a record block (see
[the protocol](#record-exactly-protocol) at the bottom); a delta is only
auditable when both of its endpoints are.

## Postgres

### Per-table sizes, largest first (heap / index / TOAST split)

```sql
SELECT c.oid::regclass                          AS relation,
       pg_total_relation_size(c.oid)            AS total_bytes,
       pg_relation_size(c.oid)                  AS heap_bytes,
       pg_indexes_size(c.oid)                   AS index_bytes,
       pg_total_relation_size(c.oid)
         - pg_relation_size(c.oid)
         - pg_indexes_size(c.oid)               AS toast_and_map_bytes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
ORDER BY total_bytes DESC
LIMIT 50;
```

`pg_total_relation_size` includes heap + all indexes + TOAST;
`pg_relation_size` is the heap alone. For a bounded-ingest snapshot of one
table, capture the `total_bytes` of that table (and of any tables its write
path touches — audit tables, outbox, join tables).

### Whole-database size

```sql
SELECT current_database()                          AS db,
       pg_database_size(current_database())        AS bytes,
       pg_size_pretty(pg_database_size(current_database())) AS pretty;
```

Record `bytes`, not `pretty` — pretty output rounds to a granularity that
can swallow the whole delta.

### Per-schema roll-up

```sql
SELECT n.nspname                                  AS schema,
       SUM(pg_total_relation_size(c.oid))         AS total_bytes
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'm', 't')
GROUP BY n.nspname
ORDER BY total_bytes DESC;
```

### Bloat signal (dead tuples on the biggest tables)

```sql
SELECT relname, n_live_tup, n_dead_tup,
       last_vacuum, last_autovacuum
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 25;
```

High `n_dead_tup` means table size overstates live data — and that
autovacuum may shrink files *between your snapshots*. Prefer a quiet window;
if `last_autovacuum` moved during your measurement, re-measure.

### WAL retained on disk (needs `pg_monitor`)

```sql
SELECT COALESCE(SUM(size), 0) AS wal_bytes FROM pg_ls_waldir();
SELECT slot_name, active,
       pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) AS retained_bytes
FROM pg_replication_slots;
```

An inactive replication slot silently retains WAL forever — a classic
"database keeps growing" mechanism.

## Supabase notes

- Run the Postgres queries above in the SQL editor or over a read-only
  connection. The dashboard's "Database size" tile lags and rounds — never
  use it for delta endpoints.
- **Storage (files) is not in the database size.** File *metadata* lives in
  `storage.objects`; the bytes live in object storage. Size the buckets from
  metadata:

  ```sql
  SELECT bucket_id,
         COUNT(*)                              AS objects,
         SUM((metadata->>'size')::bigint)      AS bytes
  FROM storage.objects
  GROUP BY bucket_id
  ORDER BY bytes DESC;
  ```

- Row-level security can hide rows from the connecting role; size with a
  role that sees all rows or the numbers undercount.
- Hosted plans meter database size, storage, and egress separately — map
  each line of the bill to a source before attributing anything.

## Object storage

### Bucket/prefix size — full listing (S3)

```bash
aws s3 ls "s3://<bucket>/<prefix>" --recursive --summarize | tail -3
```

**Pagination caveat:** this lists every object client-side — O(object count)
API calls. Fine up to a few million objects; beyond that use S3 Inventory or
the CloudWatch metric below. If a listing is interrupted, its partial
"Total Size" is garbage — rerun to completion or don't record it.

### Bucket size — CloudWatch metric (absolutes only)

```bash
aws cloudwatch get-metric-statistics \
  --namespace AWS/S3 --metric-name BucketSizeBytes \
  --dimensions Name=BucketName,Value=<bucket> Name=StorageType,Value=StandardStorage \
  --start-time <iso-start> --end-time <iso-end> \
  --period 86400 --statistics Average
```

Updated roughly daily and lagging — usable for step-2 bounding and step-5
verification, **never for bounded-ingest delta endpoints**.

### Version listing — estimating the retention multiplier

```bash
aws s3api list-object-versions --bucket <bucket> --prefix <prefix> \
  --max-items 1000 \
  --query '{current:    length(Versions[?IsLatest]),
            noncurrent: length(Versions[?!IsLatest]),
            delete_markers: length(DeleteMarkers)}'
```

`(current + noncurrent) / current` on a representative prefix approximates
the `retention_versions` knob for the measurements file. **Sampling caveat:**
`--max-items` looks at the first page(s) only — sample several distinct
prefixes (old and new data age differently) before trusting the ratio.
Noncurrent versions are the classic answer to "where are the petabytes".

### GCS equivalents

```bash
gcloud storage du --summarize "gs://<bucket>"
gcloud storage ls --all-versions "gs://<bucket>/<prefix>/**" | head -1000
```

### Backups / snapshots (step-5 verification)

```bash
aws rds describe-db-snapshots --db-instance-identifier <instance> \
  --query 'DBSnapshots[].{id:DBSnapshotIdentifier,created:SnapshotCreateTime,gb:AllocatedStorage}'
```

Count × size × retention window; compare against the backup line on the
bill.

## Record-exactly protocol

Paste one block per snapshot into the audit appendix of the analysis repo.
Nothing in `raw_output` may be edited, rounded, or summarized.

```
### <source> — <before|after> — run by <name/role>
when_utc: <e.g. 2026-01-15T14:02:31Z>
command: |
  <the query/command VERBATIM, placeholders already substituted>
raw_output: |
  <verbatim paste of everything the command printed>
notes: <concurrent jobs observed (vacuum/compaction/backup), anomalies, or "none">
```

Rules:

- The **same command verbatim** for the before and after snapshot of a
  source — a changed filter silently changes what the delta means.
- Timestamp in UTC, taken when the command *ran*, not when it was pasted.
- Note anything else running in the window (autovacuum, compaction,
  lifecycle rules, backups); if a background job touched the source between
  snapshots, the delta is suspect — re-measure.
- These blocks are what make every MEASURED number in the report traceable;
  a snapshot without its block is a rumor.
