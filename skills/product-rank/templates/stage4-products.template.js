export const meta = {
  name: 'stage4-products',
  description: 'Product decomposition: shipped-tool self-tests, parallel fine-grained miners (incl. a latent miner) over the component registry + gap register, ONE registrar minting PRD ids and filling TTFD via tool, adversarially verified review; ends at hard Gate P1',
  whenToUse: 'Stage 4 of the product-decomposition -> competitive-ranking chain. Run ONLY per the handoff protocol (copy-paste kickoff prompt / explicit gate approval) after the spec-gap-invest stages are approved: the component registry and the calibrated gap register are its inputs. Optional args: {startAtPhase: 1..4}.',
  phases: [
    { title: 'Tooling', detail: 'run product_catalog_check.py --self-test + product_ttfd.py --self-test (the tools SHIP with the product-rank skill — verify, never rebuild)' },
    { title: 'Mine', detail: 'parallel miners, one distinct slice each plus ONE latent miner; over-generate under code-evidence primacy; fixed-path shard TSVs with TMP ids' },
    { title: 'Reconcile', detail: 'ONE registrar: dedupe/merge/split (every decision logged), mint PRD ids ONCE, fill TTFD via tool, both validators must exit 0' },
    { title: 'Review', detail: 'coverage + boundary lenses + ONE top-tier adversarial verifier that EXECUTES the tools; fix loop bounded at 2; hard Gate P1' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Tooling 2=Mine 3=Reconcile 4=Review.
// Later phases read ONLY the fixed paths below, never in-memory hand-offs,
// so skipping completed phases is safe after a session death: check which
// fixed-path outputs exist, start at the first incomplete phase.
//
// RUNTIME TRAP: args may arrive as a JSON string depending on the harness —
// parse defensively or startAtPhase is silently ignored.
const ARGS = (typeof args === 'string') ? JSON.parse(args) : args
const START = (ARGS && ARGS.startAtPhase) || 1

// ---- Fixed paths (EDIT per engagement; every path absolute — subagent ----
// ---- cwd is not guaranteed — and fixed: never timestamped or renamed)  ----
const ROOT = '{{ENGAGEMENT_ROOT}}'
const ORCH = '{{ORCHESTRATION_DIR}}' // e.g. ROOT + '/docs/orchestration'
const CONTRACT = ORCH + '/file-contract.md'
const SCHEMAS = ORCH + '/schemas.md'
const CONFIG = '{{ENGAGEMENT_CONFIG}}' // engagement.toml (repo names/paths for evidence-on-disk checks)
const SKILL = '{{PRODUCT_RANK_SKILL_DIR}}' // absolute path to .../skills/product-rank
const REGISTRY = '{{COMPONENT_REGISTRY_JSON}}' // spec-gap-invest output: component registry
const REG_TSV = '{{GAP_REGISTER_TSV}}' // spec-gap-invest output: calibrated efforts + deps DAG
const PROD = '{{PRODUCTS_DIR}}' // e.g. ROOT + '/docs/products'
const CATALOG = PROD + '/product-catalog.tsv'
const CAT_SCHEMA = '{{CATALOG_SCHEMA_JSON}}' // enum lists (verticals/platforms/shards/...) for this engagement
const CHECK_PY = SKILL + '/scripts/product_catalog_check.py'
const TTFD_PY = SKILL + '/scripts/product_ttfd.py'
const CHECK_CMD = 'python3 ' + CHECK_PY + ' ' + CATALOG + ' --registry ' + REGISTRY + ' --config ' + CONFIG + ' --schema ' + CAT_SCHEMA
const TTFD_CMD = 'python3 ' + TTFD_PY + ' ' + CATALOG + ' ' + REG_TSV
// Determinism: both tools are deterministic (no RNG, no wall-clock); TTFD is
// pure arithmetic over the gap register — any "estimate" that does not trace
// to a register row is a review finding, not a judgment call. The adversarial
// verifier byte-diffs double runs.

const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + CONTRACT + ' (directory/naming/ID conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (the 16-column product-catalog spec, evidence escaping rule, TTFD definition, StructuredOutput contracts)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies or row data in StructuredOutput (oversized replies void the run).',
  // OVERLAY SLOT: inline the engagement's verbatim known-trap corrections
  // (stale docs that mis-locate capabilities, PARTIAL-not-absent surfaces).
  '{{KNOWN_TRAPS}}',
].join('\n')

const CODE_EVIDENCE_PRIMACY = [
  'CODE-EVIDENCE PRIMACY (hard rule): docs may suggest WHERE to search but NEVER serve as evidence for built capability — every live-surface claim cites <repo>:path[:symbol] evidence entries you verified exist on disk. registry:/doc: entries are for descoped/latent candidates only. The stale-doc trap applies: a doc: entry locates a claim, it never proves capability.',
].join('\n')

const MONETIZATION_FACTS = [
  'MONETIZATION FACTS (verified during earlier stages; use for the monetization_today column, and verify anything you extend):',
  '{{MONETIZATION_FACTS}}', // EDIT: which repo has live billing, which have designed-unpriced metering, which have API keys only, verticals in play
].join('\n')

// One distinct slice per miner — disjoint partitions of the portfolio plus
// ONE latent miner for what is NOT shipping as a live surface. Never N
// clones of the same prompt. Shard names must be lowercase tokens (they
// become TMP-<shard>-<nn> ids; list them in the schema JSON `shards` key).
const MINERS = [
  { name: '{{SHARD_A}}', brief: 'EDIT: repo/platform slice A — the buyer-visible surfaces to mine (non-exhaustive; over-generate).' },
  { name: '{{SHARD_B}}', brief: 'EDIT: repo/platform slice B. Add one entry per product repo/platform; the anchor product itself MUST appear as a candidate row in its owning shard.' },
  { name: 'latent', brief: 'NO single repo — you mine what is NOT shipping as a live surface: (1) every status=descoped row of ' + REGISTRY + ' — judge which are sellable products in their own right (source=descoped, evidence registry:<component_id> plus any code stubs); (2) spec-only latent assets: {{LATENT_SOURCES}}. Do NOT duplicate the obvious live surfaces the other miners own — your value is the long tail.' },
]

const TOOL_OUT = { type: 'object', required: ['catalogCheckSelfTest', 'ttfdSelfTest', 'notes'], additionalProperties: false, properties: { catalogCheckSelfTest: { type: 'number' }, ttfdSelfTest: { type: 'number' }, notes: { type: 'array', maxItems: 3, items: { type: 'string', maxLength: 200 } } } }
const MINER_OUT = { type: 'object', required: ['shard', 'candidates', 'shardPath', 'notesPath', 'flags'], additionalProperties: false, properties: { shard: { type: 'string' }, candidates: { type: 'number' }, shardPath: { type: 'string' }, notesPath: { type: 'string' }, flags: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const RECONCILE_OUT = { type: 'object', required: ['rows', 'merges', 'exclusions', 'validatorExit', 'ttfdCheckExit', 'issues'], additionalProperties: false, properties: { rows: { type: 'number' }, merges: { type: 'number' }, exclusions: { type: 'number' }, validatorExit: { type: 'number' }, ttfdCheckExit: { type: 'number' }, issues: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

// ---------- Phase 1: Tooling (verify the SHIPPED tools — never rebuild) ----------
if (START <= 1) {
  phase('Tooling')
  const t = await agent([
    GROUNDING,
    'TASK: verify the stage-4 tools that ship with the product-rank skill (verify, do NOT rebuild or edit them):',
    'RUN `python3 ' + CHECK_PY + ' --self-test` and `python3 ' + TTFD_PY + ' --self-test` and report both exit codes.',
    'product_ttfd.py imports schedule()/toposort_check() from the sibling spec-gap-invest skill by path. If its self-test exits 2 complaining that investment_model.py is missing, STOP and report — the spec-gap-invest skill must be installed/complete before this stage can run.',
  ].join('\n\n'), { label: 'tool:selftests', phase: 'Tooling', effort: 'low', schema: TOOL_OUT })
  if (!t || t.catalogCheckSelfTest !== 0 || t.ttfdSelfTest !== 0) throw new Error('Stage-4 tool self-tests failed (check=' + (t && t.catalogCheckSelfTest) + ', ttfd=' + (t && t.ttfdSelfTest) + ') — fix the environment before mining')
}

// ---------- Phase 2: Mine (parallel, fixed-path shards, over-generate) ----------
if (START <= 2) {
  phase('Mine')
  await parallel(MINERS.map(m => () => agent([
    GROUNDING,
    CODE_EVIDENCE_PRIMACY,
    MONETIZATION_FACTS,
    'TASK: product miner, shard `' + m.name + '`. ' + m.brief,
    'A candidate = a sellable unit with a NAMEABLE buyer persona (a role at a sized firm — never "everyone"/"SMBs"; the validator rejects generic segments) that could carry its own price. OVER-GENERATE: when in doubt, emit the row — the registrar dedupes and merges; a missed sellable asset is the failure mode this fan-out exists to prevent. Target 4-10 rows per repo shard (latent shard: as many as the descoped rows + spec items genuinely support).',
    'INPUTS beyond grounding: ' + REGISTRY + ' (component ids for the component_ids FK column — every row needs >= 1) and the evidence inventories named in the file contract.',
    'WRITE (a) your shard ' + PROD + '/catalog/shards/' + m.name + '.tsv — full 16-column header per schemas.md, product_id = TMP-' + m.name + '-<nn>, ttfd columns EMPTY (the registrar fills them via tool); (b) your narrative ' + PROD + '/catalog/notes/' + m.name + '.md — per-candidate evidence walk-through plus any boundary calls you were unsure about (merge/split suggestions for the registrar).',
  ].join('\n\n'), { label: 'mine:' + m.name, phase: 'Mine', effort: 'medium', schema: MINER_OUT })))
}

// ---------- Phase 3: Reconcile (ONE registrar mints ids, validators gate) ----------
if (START <= 3) {
  phase('Reconcile')
  const r = await agent([
    GROUNDING,
    CODE_EVIDENCE_PRIMACY,
    'TASK: registrar/reconciler. Merge the shard TSVs in ' + PROD + '/catalog/shards/ into ' + CATALOG + ':',
    '1. DEDUPE across shards (the same underlying asset mined twice); MERGE rows that are features of one sellable unit; SPLIT rows that bundle two nameable buyers. Land inside the validator row band. Record EVERY dedupe/merge/split/exclusion with a one-line reason in ' + PROD + '/catalog/merge-decisions.md, including the shard TMP ids consumed.',
    '2. Mint PRD-<nn> ids ONCE: sort accepted rows by (platform, name), assign PRD-01.. in that order, and record the assignment table in merge-decisions.md. These ids are PERMANENT — later exclusions leave holes, rows are never renumbered.',
    '3. Run `' + CHECK_CMD + ' --pre-ttfd` (must exit 0), then `' + TTFD_CMD + ' --fill`, then the strict `' + CHECK_CMD + '` and `' + TTFD_CMD + ' --check` (both must exit 0). Fix offending CELLS on failure (never invent evidence — an unverifiable claim downgrades honestly to a flag in issues) and re-run.',
    '4. Derive ' + PROD + '/product-catalog.json mechanically from the TSV.',
    'Report the FINAL exit codes.',
  ].join('\n\n'), { label: 'reconcile:catalog', phase: 'Reconcile', effort: 'high', schema: RECONCILE_OUT })
  if (!r || r.validatorExit !== 0 || r.ttfdCheckExit !== 0) throw new Error('Catalog invalid after reconcile (validator=' + (r && r.validatorExit) + ', ttfd=' + (r && r.ttfdCheckExit) + ') — fix shards and re-run with startAtPhase 3')
  log('Catalog reconciled: ' + r.rows + ' products (' + r.merges + ' merges, ' + r.exclusions + ' exclusions), validator + ttfd-check clean')
}

// ---------- Phase 4: Review + bounded fix loop ----------
const LENSES = [
  { key: 'coverage', model: 'opus', prompt: 'LENS: coverage — anything sellable missed? Sweep the sources the miners were pointed at PLUS ones they were not: {{COVERAGE_SOURCES}} and every status=descoped row of ' + REGISTRY + ' — every descoped component must be either inside some product\'s component_ids, excluded with a reason in catalog/merge-decisions.md, or reported here as a finding. A buyer-visible surface with no catalog row and no exclusion reason is a HIGH finding. ' + CODE_EVIDENCE_PRIMACY },
  { key: 'boundary', model: 'opus', prompt: 'LENS: boundary — is each row a sellable unit? For EVERY catalog row check: buyer is a nameable persona (a generic segment is a violation), one_liner names what is paid for, standalone=no rows name their bundle in evidence_note, monetization_today matches the verified facts, vertical/platform/variant_fit consistent with the evidence, component_ids actually constitute the product (no kitchen-sink FK lists), and the row is neither a feature masquerading as a product (merge candidate) nor two products stapled together (split candidate).' },
  { key: 'verify', model: 'fable', prompt: 'LENS: adversarial verifier — verify by EXECUTING, not reading. (1) RUN `python3 ' + CHECK_PY + ' --self-test`, `python3 ' + TTFD_PY + ' --self-test`, `' + CHECK_CMD + '` and `' + TTFD_CMD + ' --check` yourself; all four must exit 0. (2) HAND-RE-DERIVE the TTFD of TWO products (one live-surface with a non-trivial closure and one source=descoped/latent row): build the closure from ' + REG_TSV + ' per the TTFD definition yourself, schedule it by hand, and compare to the catalog cells and to `' + TTFD_CMD + ' --explain <id>`; any mismatch is a HIGH finding. (3) FK/count checks with your own commands: every component_ids entry exists in ' + REGISTRY + ', row count inside the band, product-catalog.json exactly derivable from the TSV. (4) Adversarially spot-check 3 evidence cells the other lenses are least likely to touch (latent rows, doc:/registry: entries).' },
]

const runReview = keys => parallel(LENSES.filter(l => keys.includes(l.key)).map(l => () => agent([
  GROUNDING,
  'You are reviewing the Stage-4 product catalog: ' + CATALOG + ', product-catalog.json, and catalog/{shards,notes,merge-decisions.md} under ' + PROD + '.',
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
      CODE_EVIDENCE_PRIMACY,
      'TASK: fix these review findings in the Stage-4 artifacts (catalog TSV+json, merge-decisions.md, notes). Evidence corrections must be re-verified against code; row additions/merges/splits keep PRD ids stable for surviving rows (new rows take the next free serial; removed rows leave holes — never renumber). After ANY catalog edit re-run: `' + TTFD_CMD + ' --fill`, then `' + CHECK_CMD + '` and `' + TTFD_CMD + ' --check` (must exit 0), and regenerate product-catalog.json. Skip (with reason) findings you judge wrong.',
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['verify']))]
    results = (await runReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  const unresolved = failing.flatMap(r => r.findings.filter(f => f.severity !== 'low'))
  return {
    stage: 4,
    status: failing.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds,
    unresolved,
    next: 'Session: run the session-level checks, commit per file-contract.md (explicit paths, never git add -A), update RUN-LOG.md, present the Gate-P1 summary (candidate table + merges/splits/exclusions + fallback-priced products, unresolved findings NAMED), then END TURN and wait for explicit user approval. Do NOT start stage 5.',
  }
}
return { stage: 4, status: 'phases-skipped-per-startAtPhase', startAtPhase: START }
