export const meta = {
  name: '{{STAGE_NAME}}',
  description: 'One stage of a gated multi-session pipeline: validator-first tooling, parallel fixed-path producers, single merger, adversarially verified review with a bounded fix loop',
  whenToUse: 'Run ONLY per the handoff protocol in HANDOFF.md (copy-paste kickoff prompt / explicit gate approval). Optional args: {startAtPhase: 1..4}.',
  phases: [
    { title: 'Tooling', detail: 'validator + planted-violation fixture + --self-test — BEFORE any producer runs' },
    { title: 'Produce', detail: 'parallel producers, one distinct slice each, fixed-path shard outputs' },
    { title: 'Merge', detail: 'ONE merger: merge shards, mint canonical IDs, run the validator (throw on nonzero exit)' },
    { title: 'Review', detail: 'mechanical review lenses + ONE top-tier adversarial verifier that EXECUTES; fix loop bounded at 2' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Tooling 2=Produce 3=Merge 4=Review.
// Later phases read ONLY the fixed paths below (see file-contract.md), never
// in-memory hand-offs, so skipping completed phases is safe after a session
// death: check which fixed-path outputs exist, start at the first incomplete
// phase.
//
// RUNTIME TRAP: args may arrive as a JSON string depending on the harness —
// parse defensively or startAtPhase is silently ignored.
const ARGS = (typeof args === 'string') ? JSON.parse(args) : args
const START = (ARGS && ARGS.startAtPhase) || 1

// ---- Fixed paths (EDIT per stage; every path absolute — subagent cwd is ----
// ---- not guaranteed — and fixed: never timestamped, never renamed)      ----
const ROOT = '{{ENGAGEMENT_ROOT}}'
const ORCH = '{{ORCHESTRATION_DIR}}'
const CONTRACT = ORCH + '/file-contract.md'
const SCHEMAS = ORCH + '/schemas.md'
const OUT = ROOT + '/docs/stage-outputs' // EDIT: this stage's output dir per file-contract.md
const SHARDS = OUT + '/shards' // per-producer shard TSVs (fixed names — they survive mid-run session death)
const REGISTER = OUT + '/register.tsv' // canonical merged artifact (TSV-canonical; any JSON twin is derived)
const VALIDATOR = ROOT + '/docs/tools/register_check.py' // EDIT: this stage's validator (built in phase 1)
const VALIDATE_CMD = 'python3 ' + VALIDATOR + ' ' + REGISTER
// Determinism (any stage-built tool/engine): fixed seed in code, single RNG
// consumed in fixed order, sorted() around every dict/set iteration,
// json sort_keys, no wall-clock in outputs. Verification = two cold runs
// byte-identical (the adversarial verifier diffs them).

// One distinct slice per producer — distinct angles/partitions of the work,
// never N clones of the same prompt.
const SLICES = [
  { name: 'slice-a', scope: 'EDIT: first disjoint partition of the work' },
  { name: 'slice-b', scope: 'EDIT: second disjoint partition of the work' },
]

// Every subagent starts with ZERO context: ground it in the contract files,
// then restate the two output disciplines. RUNTIME TRAP: skills may be
// unavailable inside workflow subagents — inline any critical procedure
// (escaping rules, fetch-fallback ladders, trap corrections) into the
// prompt text itself; never say "use skill X".
const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + CONTRACT + ' (directory/naming/ID conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (column specs, escaping rules, and StructuredOutput contracts)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies or row data in StructuredOutput (oversized replies void the run).',
  // OVERLAY SLOT (KNOWN_TRAPS): inline the engagement's verbatim known-trap
  // corrections as additional string lines here (private per-engagement
  // overlay). Evidence agents must never contradict them on the strength of
  // a stale doc citation.
  '{{KNOWN_TRAPS}}',
].join('\n')

// StructuredOutput schemas — keep every reply small (schemas.md rule 1);
// artifact content goes to the fixed paths, replies carry status/pointers.
const TOOL_OUT = { type: 'object', required: ['toolPath', 'fixturePath', 'selfTestExit'], additionalProperties: false, properties: { toolPath: { type: 'string' }, fixturePath: { type: 'string' }, selfTestExit: { type: 'number' } } }
const PRODUCER_OUT = { type: 'object', required: ['slice', 'rows', 'shardPath', 'flags'], additionalProperties: false, properties: { slice: { type: 'string' }, rows: { type: 'number' }, shardPath: { type: 'string' }, flags: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const MERGE_OUT = { type: 'object', required: ['rows', 'validatorExit', 'coverage', 'issues'], additionalProperties: false, properties: { rows: { type: 'number' }, validatorExit: { type: 'number' }, coverage: { enum: ['exact', 'mismatch'] }, issues: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

// ---------- Phase 1: Tooling (validator-first — non-negotiable) ----------
// The validator + planted-violation fixture + --self-test exist BEFORE any
// producer runs; a validator built after the producers inherits their blind
// spots. The workflow throws on nonzero validator exit.
if (START <= 1) {
  phase('Tooling')
  const t = await agent([
    GROUNDING,
    'TASK: build the register validator ' + VALIDATOR + ' exactly per the tool contract in schemas.md: usage `' + VALIDATE_CMD + '`; nonzero exit + printed violation list on every violation class the contract names (column schema, bad FK, coverage not exactly-once, escaping violations, missing-on-disk evidence paths, ordinal-sanity failures). Stdlib only, deterministic.',
    'Also build its fixture (a small clean row set PLUS one deliberate instance of EACH violation class) and a `--self-test` mode that asserts every planted violation is caught and the clean rows pass. RUN the self-test and report its exit code.',
  ].join('\n\n'), { label: 'tool:validator', phase: 'Tooling', effort: 'medium', schema: TOOL_OUT })
  if (!t || t.selfTestExit !== 0) throw new Error('Validator self-test failed — fix tooling before any producer runs')
}

// ---------- Phase 2: Produce (parallel, fixed-path shards) ----------
if (START <= 2) {
  phase('Produce')
  await parallel(SLICES.map(s => () => agent([
    GROUNDING,
    'TASK: produce shard `' + s.name + '` — ' + s.scope + '.',
    'Use temporary shard-local IDs (TMP-' + s.name + '-<nn>); canonical IDs are minted ONCE by the merger, never by producers.',
    'WRITE your rows (full column header, TSV) to ' + SHARDS + '/' + s.name + '.tsv and your narrative evidence/notes to ' + OUT + '/notes/' + s.name + '.md.',
  ].join('\n\n'), { label: 'produce:' + s.name, phase: 'Produce', effort: 'medium', schema: PRODUCER_OUT })))
}

// ---------- Phase 3: Merge (single merger mints IDs, validator gates) ----------
if (START <= 3) {
  phase('Merge')
  const m = await agent([
    GROUNDING,
    'TASK: merger. Merge the shard TSVs in ' + SHARDS + '/ into ' + REGISTER + ' (single header, deterministic row order), mint canonical IDs ONCE in the documented assignment order (exclusions leave holes; never renumber), derive any JSON twin mechanically from the TSV, and RUN the validator: `' + VALIDATE_CMD + '`. Enforce exactly-once coverage over the ID universe.',
    'If the validator fails on shard defects, fix the offending CELLS in the merged register (never invent evidence — an unverifiable claim downgrades honestly to a flag in `issues`), re-run, and report the FINAL exit code.',
  ].join('\n\n'), { label: 'merge:register', phase: 'Merge', effort: 'medium', schema: MERGE_OUT })
  if (!m || m.validatorExit !== 0 || m.coverage !== 'exact') throw new Error('Register invalid after merge (exit=' + (m && m.validatorExit) + ', coverage=' + (m && m.coverage) + ') — fix shards and re-run with startAtPhase 3')
  log('Merged ' + m.rows + ' rows, validator clean, coverage exact')
}

// ---------- Phase 4: Review + bounded fix loop ----------
// Lens defaults: each lens is a DIFFERENT review angle (never N copies), and
// exactly ONE top-tier adversarial verifier verifies by EXECUTING — it
// re-runs the validator, byte-diffs double runs of any deterministic tool,
// and hand-re-derives sample rows. Reading the diff is not verification.
const LENSES = [
  { key: 'evidence-audit', model: 'opus', prompt: 'LENS: evidence auditor. Sample >= 20% of register rows (stratified: every shard, every status enum) and RE-VERIFY each citation against the underlying source: does the referenced path/symbol exist, and does it support the row\'s claim?' },
  { key: 'consistency', model: 'opus', prompt: 'LENS: consistency reviewer. EDIT: the stage-specific judgment lens — uniform rubric/calibration application, sane spreads, dependency edges that reflect real ordering, no contradictions with the known-trap corrections.' },
  { key: 'verify', model: 'fable', prompt: 'LENS: adversarial verifier — verify by EXECUTING, not reading. (1) RUN `' + VALIDATE_CMD + '` yourself and confirm exit 0. (2) Confirm any derived twin is exactly derivable from the canonical TSV. (3) Adversarially sample rows the other lenses are least likely to have checked (low-priority, unglamorous statuses) and re-verify their evidence on disk. (4) Re-check coverage with your own independent count. Report any invariant that fails, with offending IDs.' },
]

const runReview = keys => parallel(LENSES.filter(l => keys.includes(l.key)).map(l => () => agent([
  GROUNDING,
  'You are reviewing this stage\'s outputs under ' + OUT + ' (canonical register: ' + REGISTER + ').',
  l.prompt,
  'Return lens="' + l.key + '", verdict pass|fix, findings <= 10 (each: id like ' + l.key + '-1, severity, file, summary). verdict=fix iff any high/med finding.',
].join('\n\n'), { label: 'review:' + l.key, phase: 'Review', model: l.model, effort: 'high', schema: REVIEW_OUT })))

if (START <= 4) {
  phase('Review')
  const MAX_FIX_ROUNDS = 2 // bounded — leftovers ship as NAMED findings in the gate summary, never silently dropped
  let fixRounds = 0
  let results = (await runReview(LENSES.map(l => l.key))).filter(Boolean)
  let failing = results.filter(r => r.verdict === 'fix')
  while (failing.length && fixRounds < MAX_FIX_ROUNDS) {
    fixRounds++
    log('Fix round ' + fixRounds + '/' + MAX_FIX_ROUNDS + ': ' + failing.map(r => r.lens).join(', ') + ' failed')
    await agent([
      GROUNDING,
      'TASK: fix these review findings in the stage outputs under ' + OUT + '. Corrections must be re-verified against the underlying source; honest downgrades are fine, invented evidence is not. After edits re-run `' + VALIDATE_CMD + '` and regenerate any derived twin. Skip (with reason) findings you judge wrong.',
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['verify']))]
    results = (await runReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  const unresolved = failing.flatMap(r => r.findings.filter(f => f.severity !== 'low'))
  return {
    stage: '{{STAGE_NAME}}',
    status: failing.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds,
    unresolved,
    next: 'Session: commit per file-contract.md (explicit paths, never git add -A), update RUN-LOG.md, present the gate decision summary (unresolved findings NAMED), then END TURN and wait for explicit user approval. Do NOT start the next stage.',
  }
}
return { stage: '{{STAGE_NAME}}', status: 'phases-skipped-per-startAtPhase', startAtPhase: START }
