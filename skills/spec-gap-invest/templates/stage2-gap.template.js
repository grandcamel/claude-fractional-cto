export const meta = {
  name: 'stage2-gap',
  description: 'Component-level gap analysis: validator-first tooling, mechanical inventories, evidence slices under code-evidence primacy, register merge with exactly-once coverage, single calibrated estimator with published holdout, adversarial review',
  whenToUse: 'Stage 2 of the spec->gap->invest chain — run ONLY after explicit Gate-1 approval (see HANDOFF.md). Optional args: {startAtPhase: 1..6}.',
  phases: [
    { title: 'Tooling', detail: 'gap_register_check.py --self-test MUST pass before any producer runs' },
    { title: 'Inventory', detail: 'mechanical scouts: function + schema/migration catalogs (no judgments)' },
    { title: 'Evidence', detail: 'evidence agents partitioned by registry section — code-evidence primacy, NO effort estimates' },
    { title: 'Register', detail: 'ONE registrar merges shards, runs validator, exactly-once coverage' },
    { title: 'Calibrate', detail: 'calibration from measured delivery, then ONE estimator + published holdout' },
    { title: 'Review', detail: 'review lenses + ONE verifier that RUNS the validator; fix loop bounded at 2' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Tooling 2=Inventory 3=Evidence
// 4=Register 5=Calibrate 6=Review. Later phases read ONLY fixed paths
// (file-contract.md), so skipping completed phases is safe.
// RUNTIME TRAP: args may arrive as a JSON string — parse defensively.
const ARGS = (typeof args === 'string') ? JSON.parse(args) : args
const START = (ARGS && ARGS.startAtPhase) || 1

// ---- Fixed paths (fill the {{...}} slots; all absolute, never renamed) ----
const ROOT = '{{ENGAGEMENT_ROOT}}'
const ORCH = '{{ORCHESTRATION_DIR}}'
const PLUGIN = '{{PLUGIN_ROOT}}'                      // claude-fractional-cto checkout
const BRIEF = ORCH + '/grounding/current-state-brief.md'
const CONTRACT = ORCH + '/file-contract.md'
const SCHEMAS = ORCH + '/schemas.md'
const REGISTRY = '{{REGISTRY_PATH}}'                  // Stage-1 component-registry.json
const CONFIG = ROOT + '/engagement.toml'
const GA = ROOT + '/docs/gap-analysis'                // EDIT if file-contract.md says otherwise
const REG_TSV = GA + '/gap-register.tsv'
const VALIDATOR = PLUGIN + '/skills/spec-gap-invest/scripts/gap_register_check.py'
const VALIDATE_CMD = 'python3 ' + VALIDATOR + ' ' + REG_TSV + ' --registry ' + REGISTRY + ' --config ' + CONFIG
const CALIBRATE = PLUGIN + '/skills/velocity-baseline/scripts/calibrate_effort.py'

const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + BRIEF + ' (verified current-state capability map with Known Traps corrections)',
  '- ' + CONTRACT + ' (directory/naming/ID conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (register column spec incl. the evidence-cell escaping rule, and StructuredOutput contracts)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies or row data in StructuredOutput.',
  // OVERLAY SLOT: verbatim known-trap corrections (stale docs that mislocate
  // capability, "absent" features that are actually partial, ...). Evidence
  // agents must never contradict these on the strength of a doc citation.
  '{{KNOWN_TRAPS}}',
].join('\n')

const CODE_EVIDENCE_PRIMACY = [
  'CODE-EVIDENCE PRIMACY (hard rule): docs may suggest WHERE to search but NEVER serve as evidence — every met/partial claim cites repo:path[:symbol] entries you verified exist; every absent claim records the search terms you actually ran (evidence cell `absent:<terms>`).',
  'TOOLS: use Grep/Read (and any configured code-intel search) directly against the repo clones under the paths in engagement.toml.',
].join('\n')

// One evidence slice per Stage-1 section — disjoint partitions of the
// registry, never N clones of the same prompt. EDIT to match the Stage-1
// section list.
const SLICES = [
  { name: 's1-ingestion', section: 'S1', scope: 'components owned by section S1 (EDIT scope description)' },
  { name: 's2-core', section: 'S2', scope: 'components owned by section S2 (EDIT)' },
  { name: 's3-execution', section: 'S3', scope: 'components owned by section S3 (EDIT)' },
  { name: 's4-foundation', section: 'S4', scope: 'components owned by section S4 (EDIT)' },
]

const TOOL_OUT = { type: 'object', required: ['toolPath', 'fixturePath', 'selfTestExit'], additionalProperties: false, properties: { toolPath: { type: 'string' }, fixturePath: { type: 'string' }, selfTestExit: { type: 'number' } } }
const INV_OUT = { type: 'object', required: ['path', 'entryCount', 'notes'], additionalProperties: false, properties: { path: { type: 'string' }, entryCount: { type: 'number' }, notes: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 200 } } } }
const EVIDENCE_OUT = { type: 'object', required: ['slice', 'rows', 'met', 'partial', 'absent', 'descoped', 'shardPath', 'flags'], additionalProperties: false, properties: { slice: { type: 'string' }, rows: { type: 'number' }, met: { type: 'number' }, partial: { type: 'number' }, absent: { type: 'number' }, descoped: { type: 'number' }, shardPath: { type: 'string' }, flags: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const REGISTRAR_OUT = { type: 'object', required: ['rows', 'validatorExit', 'coverage', 'issues'], additionalProperties: false, properties: { rows: { type: 'number' }, validatorExit: { type: 'number' }, coverage: { enum: ['exact', 'mismatch'] }, issues: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const CALIB_OUT = { type: 'object', required: ['referenceCount', 'medianDurableLocWkCurrent', 'medianDurableLocWkFloor', 'bands'], additionalProperties: false, properties: { referenceCount: { type: 'number' }, medianDurableLocWkCurrent: { type: 'number' }, medianDurableLocWkFloor: { type: 'number' }, bands: { type: 'string', maxLength: 400 } } }
const EST_OUT = { type: 'object', required: ['rowsEstimated', 'holdoutErrorX', 'bandsWidened', 'validatorExit'], additionalProperties: false, properties: { rowsEstimated: { type: 'number' }, holdoutErrorX: { type: 'number' }, bandsWidened: { type: 'boolean' }, validatorExit: { type: 'number' } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

// ---------- Phase 1: Tooling (validator-first — non-negotiable) ----------
// The validator ships with the plugin, but it still runs BEFORE any producer:
// a validator verified after the producers inherits their blind spots.
if (START <= 1) {
  phase('Tooling')
  const t = await agent([
    GROUNDING,
    'TASK: tooling verification. RUN `python3 ' + VALIDATOR + ' --self-test` and report its exit code as selfTestExit (toolPath = the validator path, fixturePath = its fixtures dir).',
    'Then confirm the run-mode contract against ' + SCHEMAS + ': usage `' + VALIDATE_CMD + '`; nonzero exit + printed violation list on every violation class the contract names (column schema, bad FK, coverage not exactly-once, evidence-path missing on disk, `;`-escaping, deps cycle, p90 < p50, maturity range, estimated-row-without-band). If the engagement needs extra columns or enums, extend via the registry-level enum keys (variants/phase_hints/maturity_item_range) — never fork the validator.',
  ].join('\n\n'), { label: 'tool:validator', phase: 'Tooling', effort: 'low', schema: TOOL_OUT })
  if (!t || t.selfTestExit !== 0) throw new Error('Validator self-test failed — fix tooling before any producer runs')
}

// ---------- Phase 2: Inventory (mechanical scouts — no judgments) ----------
if (START <= 2) {
  phase('Inventory')
  await parallel([
    () => agent([
      GROUNDING,
      'TASK: mechanical function/service catalog for every repo listed in ' + CONFIG + '. For each repo: list every function/service/worker module with a one-line purpose read from its entry file. Pure ls/grep/read work — no judgments.',
      'WRITE to ' + GA + '/evidence/inventories/functions.md, grouped by repo.',
    ].join('\n\n'), { label: 'inventory:functions', phase: 'Inventory', model: 'sonnet', effort: 'low', schema: INV_OUT }),
    () => agent([
      GROUNDING,
      'TASK: mechanical schema/migration catalog for every repo listed in ' + CONFIG + ': migration counts, table names extracted from CREATE TABLE statements, grouped by prefix family. Pure ls/grep work — no judgments.',
      'WRITE to ' + GA + '/evidence/inventories/schema-migrations.md, grouped by repo.',
    ].join('\n\n'), { label: 'inventory:schema', phase: 'Inventory', model: 'sonnet', effort: 'low', schema: INV_OUT }),
  ])
}

// ---------- Phase 3: Evidence (parallel slices; estimation FORBIDDEN) ----------
if (START <= 3) {
  phase('Evidence')
  await parallel(SLICES.map(s => () => agent([
    GROUNDING,
    CODE_EVIDENCE_PRIMACY,
    'TASK: evidence slice `' + s.name + '` — spec-vs-actual for ' + s.scope + '.',
    'INPUTS: read ' + REGISTRY + ' and filter to your components via the checklist section column (section=' + s.section + '); read your spec section; use the inventories in ' + GA + '/evidence/inventories/ to target searches.',
    'For EVERY owned component produce one register row (status met|partial|absent|descoped) with evidence per the escaping rule in schemas.md. Record scope observables in the slice doc: tables/functions/integrations a build would touch, nearest-analog existing subsystem, within-slice deps, proposed maturity_items, phase_hint, commercial_weight.',
    'DO NOT ESTIMATE EFFORT — leave scope_class, effort_wk_p50, effort_wk_p90, basis EMPTY. A single calibrated estimator fills them later; N agents inventing week-counts is the failure mode this design exists to prevent.',
    'Use temporary shard-local IDs only where the contract says so; canonical coverage is enforced by the registrar, never by you.',
    'WRITE the narrative evidence to ' + GA + '/evidence/slices/' + s.name + '.md and the rows (full 17-column header, TSV) to ' + GA + '/register/shards/' + s.name + '.tsv.',
  ].join('\n\n'), { label: 'evidence:' + s.name, phase: 'Evidence', effort: 'medium', schema: EVIDENCE_OUT })))
}

// ---------- Phase 4: Register (ONE registrar; validator gates) ----------
if (START <= 4) {
  phase('Register')
  const r = await agent([
    GROUNDING,
    'TASK: registrar. Merge the shard TSVs in ' + GA + '/register/shards/ into ' + REG_TSV + ' (single header, rows sorted by gap_id), derive ' + GA + '/gap-register.json mechanically from the TSV (TSV is canonical), and RUN the validator: `' + VALIDATE_CMD + '`. Enforce exactly-once coverage: every component in ' + REGISTRY + ' (specced AND descoped) has exactly one row.',
    'If the validator fails on shard defects (bad escaping, missing evidence paths, FK typos), fix the offending CELLS in the merged register (never invent evidence — a broken met/partial citation you cannot verify downgrades honestly to a flag in `issues`), re-run, and report the FINAL exit code. Effort columns stay empty at this phase.',
  ].join('\n\n'), { label: 'registrar:merge', phase: 'Register', effort: 'medium', schema: REGISTRAR_OUT })
  if (!r || r.validatorExit !== 0 || r.coverage !== 'exact') throw new Error('Register invalid after merge (exit=' + (r && r.validatorExit) + ', coverage=' + (r && r.coverage) + ') — fix shards and re-run with startAtPhase 4')
  log('Register merged: ' + r.rows + ' rows, validator clean, coverage exact')
}

// ---------- Phase 5: Calibrate (calibrator THEN estimator — sequenced) ----------
// EVIDENCE/ESTIMATION SEPARATION: evidence agents observe, ONE estimator
// prices. HOLDOUT PUBLICATION RULE: the estimator blind-prices the held-out
// reference subsystems and PUBLISHES the multiplicative error; if max error
// > 2x, p50 stays unchanged and every p90 is widened to p50 x ceil(error).
if (START <= 5) {
  phase('Calibrate')
  const cal = await agent([
    GROUNDING,
    'TASK: build the calibration. RUN ' + CALIBRATE + ' --config ' + CONFIG + ' --references <references.toml> per the velocity-baseline skill contract (the references file names 8-12 measured reference subsystems with file globs; it is engagement content and lives in the private overlay). It requires the velocity-baseline outputs (blame/numstat JSONs) to exist — the velocity-baseline skill is a Stage-2 prerequisite.',
    'The tool publishes the effort unit (median durable-LOC/week) at TWO rates (current DDR and the young-repo floor), XS-XL scope bands, and HOLDS OUT reference subsystems marked holdout=true (excluded from band fitting; the estimator blind-prices them).',
    'Confirm ' + GA + '/calibration/calibration.json + reference-subsystems.md exist and report the headline numbers.',
  ].join('\n\n'), { label: 'calibrate:build', phase: 'Calibrate', effort: 'high', schema: CALIB_OUT })
  if (!cal) throw new Error('Calibrator returned null — re-run with startAtPhase 5')

  const est = await agent([
    GROUNDING,
    'TASK: you are the SINGLE estimator — every effort number in the register comes from you applying one calibration uniformly. READ ' + GA + '/calibration/calibration.json + reference-subsystems.md, the register ' + REG_TSV + ', and the evidence slices in ' + GA + '/evidence/slices/ (scope observables + nearest-analog).',
    'FIRST the holdout check: blind-estimate the held-out reference subsystems from their scope observables alone (do not peek at their measured rows), then compare to measured durable-LOC/week and WRITE ' + GA + '/calibration/holdout.md with the multiplicative error. If max error > 2x: keep every p50 UNCHANGED and widen every p90 you assign to p50 x the error ceiling — and say so in holdout.md.',
    'THEN fill scope_class, effort_wk_p50, effort_wk_p90, basis for every row with status partial|absent (met/descoped stay empty). Every basis names its analogy (e.g. `analog:<reference-subsystem>@0.6x`). Units are calibrated agent-weeks at the CURRENT measured rate (the W-reduction scenario is Stage 3\'s job, not a discount you apply here). Re-run `' + VALIDATE_CMD + '` after editing and report the exit code; regenerate gap-register.json from the TSV.',
  ].join('\n\n'), { label: 'calibrate:estimate', phase: 'Calibrate', effort: 'high', schema: EST_OUT })
  if (!est || est.validatorExit !== 0) throw new Error('Estimator left the register invalid — re-run with startAtPhase 5')
  log('Estimated ' + est.rowsEstimated + ' rows; holdout error ' + est.holdoutErrorX + 'x' + (est.bandsWidened ? ' (p90 bands widened)' : ''))
}

// ---------- Phase 6: Review + bounded fix loop ----------
const LENSES = [
  { key: 'evidence-audit', model: 'opus', prompt: 'LENS: evidence auditor. Sample >= 20% of register rows (stratified: every slice, every status, all high-commercial-weight rows) and RE-VERIFY each citation against the actual code: does the file exist, does the symbol do what the evidence_note claims, does the status hold? ' + CODE_EVIDENCE_PRIMACY },
  { key: 'status-skeptic', model: 'opus', prompt: 'LENS: status skeptic — stale-doc contamination hunter. ' + CODE_EVIDENCE_PRIMACY + '\nHunt two failure classes: (1) rows whose claims trace to stale docs rather than code (check every known-trap correction is respected); (2) `absent` rows whose recorded search terms were too narrow to prove absence — re-search with better terms before accepting.' },
  { key: 'estimate-review', model: 'opus', prompt: 'LENS: estimate reasonableness. Check the calibration was applied uniformly: bases trace to named reference subsystems, scope_class consistent with the scope observables in the slice docs, p90/p50 spreads sane, deps edges reflect real build order, holdout treatment honest (published error, widening applied iff > 2x).' },
  { key: 'verify', model: 'fable', prompt: 'LENS: adversarial verifier — verify by EXECUTING, not reading. (1) RUN `' + VALIDATE_CMD + '` yourself and confirm exit 0. (2) Confirm gap-register.json is exactly derivable from the TSV. (3) Adversarially sample rows the other lenses are least likely to have checked (low commercial_weight, met-status, descoped) and verify their evidence on disk. (4) Re-check exactly-once coverage against ' + REGISTRY + ' with your own independent count. Report any invariant that fails with offending gap_ids.' },
]

const runReview = keys => parallel(LENSES.filter(l => keys.includes(l.key)).map(l => () => agent([
  GROUNDING,
  'You are reviewing the Stage-2 gap analysis: ' + REG_TSV + ', gap-register.json, evidence/ and calibration/ under ' + GA + '.',
  l.prompt,
  'Return lens="' + l.key + '", verdict pass|fix, findings <= 10 (each: id like ' + l.key + '-1, severity, file, summary). verdict=fix iff any high/med finding.',
].join('\n\n'), { label: 'review:' + l.key, phase: 'Review', model: l.model, effort: 'high', schema: REVIEW_OUT })))

if (START <= 6) {
  phase('Review')
  const MAX_FIX_ROUNDS = 2
  let fixRounds = 0
  let results = (await runReview(LENSES.map(l => l.key))).filter(Boolean)
  let failing = results.filter(r => r.verdict === 'fix')
  while (failing.length && fixRounds < MAX_FIX_ROUNDS) {
    fixRounds++
    log('Fix round ' + fixRounds + '/' + MAX_FIX_ROUNDS + ': ' + failing.map(r => r.lens).join(', ') + ' failed')
    await agent([
      GROUNDING,
      CODE_EVIDENCE_PRIMACY,
      'TASK: fix these review findings in the Stage-2 artifacts (register TSV+json, slices, calibration). Evidence corrections must be re-verified against code; status downgrades are fine, invented evidence is not. After edits re-run `' + VALIDATE_CMD + '` and regenerate gap-register.json. Skip (with reason) findings you judge wrong.',
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['verify']))]
    results = (await runReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  const unresolved = failing.flatMap(r => r.findings.filter(f => f.severity !== 'low'))
  return {
    stage: 2,
    status: failing.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds,
    unresolved,
    // GATE 2 is HARD and carries a PRE-DESIGNED CONTINGENT DECISION: decide
    // BEFORE the run what happens on the likely outcomes (e.g. "if holdout
    // error > 2x, accept widened p90s and proceed" vs "if total agent-weeks
    // > budget, descope the p3 rows before stage 3"). Fill the slot verbatim.
    next: 'HARD GATE 2. Session: commit per file-contract.md, update RUN-LOG.md, present the Gate-2 roll-up (gaps by layer/status, agent-weeks by variant, calibration holdout error from ' + GA + '/calibration/holdout.md, unresolved findings NAMED) plus the pre-designed contingent decision: {{GATE2_CONTINGENT_DECISION}}. Then END TURN and wait for explicit user approval. Do NOT start stage 3.',
  }
}
return { stage: 2, status: 'phases-skipped-per-startAtPhase', startAtPhase: START }
