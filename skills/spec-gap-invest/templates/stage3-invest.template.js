export const meta = {
  name: 'stage3-invest',
  description: 'Velocity investment model: verified effect sizes (research track, N-verifier panel) in parallel with the maturity-item estimates and scenario-engine wiring (build track), fan charts, adversarial review',
  whenToUse: 'Stage 3 of the spec->gap->invest chain — run ONLY after explicit Gate-2 approval (see HANDOFF.md). Optional args: {startAtPhase: 1|2|3}.',
  phases: [
    { title: 'Research+Build', detail: 'Track A: effect-size researchers + verifier panel + merger, IN PARALLEL WITH Track B: maturity-item estimation + engine wiring against a synthetic claims fixture' },
    { title: 'Run', detail: 'execute the engine cold, fan-charts.html, INVESTMENT-MODEL-v1.md' },
    { title: 'Review', detail: 'quant + claims-traceability lenses + reproducibility verifier; fix loop bounded at 2' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Research+Build 2=Run 3=Review.
// Later phases read ONLY fixed paths (file-contract.md).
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
const CONFIG = ROOT + '/engagement.toml'
const IM = ROOT + '/docs/investment-model'            // EDIT if file-contract.md says otherwise
const ENGINE = PLUGIN + '/skills/spec-gap-invest/scripts/investment_model.py'
const CLAIMS = IM + '/effect-sizes.json'              // Track A output (refuted-claims registry schema)
const CLAIMS_FIXTURE = IM + '/fixtures/effect-sizes.fixture.json' // Track B synthetic stand-in
const ITEMS = IM + '/maturity-items.json'
const WEEKLY = '{{WEEKLY_RECORDS_PATH}}'              // velocity-baseline tier1_weekly.json
const REG_TSV = ROOT + '/docs/gap-analysis/gap-register.tsv'
const FAN = IM + '/scenario-fan.json'
const ENGINE_CMD = 'python3 ' + ENGINE + ' --config ' + CONFIG + ' --weekly ' + WEEKLY + ' --register ' + REG_TSV + ' --items ' + ITEMS + ' --claims ' + CLAIMS + ' --out ' + FAN

const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + BRIEF + ' (verified current-state + the measured velocity baseline: portfolio DDR/waste, per-repo gradient, young-repo floor)',
  '- ' + CONTRACT + ' (directory/naming conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (effect-size/maturity-item/engine contracts)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies in StructuredOutput.',
  '{{KNOWN_TRAPS}}',
].join('\n')

// REFUTED-CLAIMS PRELOAD: paste the engagement's refuted-claims registry
// entries VERBATIM (claim text + why refuted). Preloading them is what stops
// a refuted claim from re-entering through a secondary source that still
// repeats it — any source repeating a preloaded refuted claim is tainted for
// that claim. Also restate the binding methodology rules.
const REFUTED_CLAIMS = [
  'REFUTED CLAIMS — pre-loaded verbatim from the engagement refuted-claims registry. These already FAILED verification; do NOT resurrect them, and treat any source repeating them as tainted for that claim:',
  '{{REFUTED_CLAIMS_VERBATIM}}',
  'Also binding: base-case gains enter ONLY via W-reduction (churn-waste reclaimed); raw speed-up claims are bull-case-only; every admitted effect size needs source, population, direction, interval, transfer-validity note.',
].join('\n')

const FETCH_LADDER = [
  'FETCH-FALLBACK LADDER (inlined; you have zero skill context): try WebFetch on the primary URL once -> on failure try ONE alternate mirror (abstract page instead of PDF, publisher landing page, DOI resolver) -> then a cached/aggregator copy. NEVER retry the same dead URL more than once; after 3 total failures for a source, record it in fetchFailures and move on — a placeholder-status claim beats a fabricated citation.',
].join('\n')

// One evidence FAMILY per researcher — distinct source families (an RCT
// family, an industry-report family, a field-experiment family, a
// churn/quality family), never N clones of one search. EDIT per engagement.
const FAMILIES = [
  { name: 'family-a', file: 'family-a.md', brief: 'EDIT: first evidence family (e.g. the strongest RCT on AI-assisted dev throughput). Extract effect size, CI, population, task type; check for follow-ups/replications.' },
  { name: 'family-b', file: 'family-b.md', brief: 'EDIT: second family (e.g. industry DevOps reports — PRIMARY PDFs only, never secondhand quotes).' },
  { name: 'family-c', file: 'family-c.md', brief: 'EDIT: third family (e.g. field experiments / enterprise rollouts; note task-specificity transfer problems explicitly).' },
  { name: 'family-d', file: 'family-d.md', brief: 'EDIT: fourth family (e.g. churn/rework-direction studies + maturity -> rework-reduction evidence; peer-reviewed or equivalent only).' },
]

const PANEL_N = 3 // verifiers; admission needs >= 2 of 3 admit votes

const RESEARCH_OUT = { type: 'object', required: ['family', 'path', 'claimCount', 'fetchFailures'], additionalProperties: false, properties: { family: { type: 'string' }, path: { type: 'string' }, claimCount: { type: 'number' }, fetchFailures: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 200 } } } }
const PANEL_OUT = { type: 'object', required: ['verifier', 'votes'], additionalProperties: false, properties: { verifier: { type: 'string' }, votes: { type: 'array', items: { type: 'object', required: ['claim_id', 'vote', 'note'], properties: { claim_id: { type: 'string' }, vote: { enum: ['admit', 'refute', 'insufficient'] }, note: { type: 'string', maxLength: 150 } } } } } }
const MERGE_OUT = { type: 'object', required: ['admitted', 'placeholder', 'path'], additionalProperties: false, properties: { admitted: { type: 'number' }, placeholder: { type: 'number' }, path: { type: 'string' } } }
const MATURITY_OUT = { type: 'object', required: ['itemCount', 'path', 'unmappedItems'], additionalProperties: false, properties: { itemCount: { type: 'number' }, path: { type: 'string' }, unmappedItems: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 150 } } } }
const ENGINE_OUT = { type: 'object', required: ['enginePath', 'selfTestExit', 'fixtureRunExit'], additionalProperties: false, properties: { enginePath: { type: 'string' }, selfTestExit: { type: 'number' }, fixtureRunExit: { type: 'number' } } }
const RUN_OUT = { type: 'object', required: ['engineExit', 'chartPath', 'reportPath', 'placeholderChannels'], additionalProperties: false, properties: { engineExit: { type: 'number' }, chartPath: { type: 'string' }, reportPath: { type: 'string' }, placeholderChannels: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 100 } } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

// ---------- Phase 1: Research (Track A) + Build (Track B) in parallel ----------
// The build track NEVER waits on research: the engine is wired against a
// synthetic claims fixture, and a missing/empty real claims file at run time
// means all-placeholder mode — degraded, labeled, never blocking.
if (START <= 1) {
  const trackA = async () => {
    // A1: one researcher per evidence family
    await parallel(FAMILIES.map(f => () => agent([
      GROUNDING,
      REFUTED_CLAIMS,
      FETCH_LADDER,
      'TASK: effect-size research, family `' + f.name + '`. ' + f.brief,
      'For every candidate claim write a claim block per the effect-size schema in schemas.md (a falsifiable claim sentence, source_chain from primary source outward, population, direction, interval as published, transfer note — say explicitly how the studied population differs from the target repos). Include the verbatim quoted passage + where in the source it lives, so the verifier panel can check without re-fetching.',
      'WRITE to ' + IM + '/research/claims/' + f.file + '.',
    ].join('\n\n'), { label: 'research:' + f.name, phase: 'Research', model: 'sonnet', effort: 'medium', agentType: 'general-purpose', schema: RESEARCH_OUT })))

    // A2: N-verifier panel — each verifier votes on ALL claims across all
    // families (NOT N spawns per claim; unvoted claims break the merge).
    const panel = await parallel(Array.from({ length: PANEL_N }, (_, i) => i + 1).map(n => () => agent([
      GROUNDING,
      REFUTED_CLAIMS,
      FETCH_LADDER,
      'TASK: you are verifier ' + n + ' of an independent ' + PANEL_N + '-verifier panel. READ all claims files in ' + IM + '/research/claims/ and vote admit|refute|insufficient on EVERY claim found. Admit only if: the primary source verifiably says what is claimed (spot-check by fetching where feasible), population/interval are faithfully extracted, and the claim is not on (or derived from) the pre-loaded refuted list. Be adversarial: a wrong admitted number ends up in a client deliverable.',
      'Vote on every claim — an unvoted claim breaks the merge.',
    ].join('\n\n'), { label: 'panel:verifier' + n, phase: 'Research', model: 'opus', effort: 'high', agentType: 'general-purpose', schema: PANEL_OUT })))

    // A3: merge votes -> effect-sizes.json (>= 2/3 admit -> admitted, else placeholder)
    const votes = panel.filter(Boolean)
    return agent([
      GROUNDING,
      REFUTED_CLAIMS,
      'TASK: merge the panel votes into ' + CLAIMS + ' (refuted-claims registry schema: {"version":1,"claims":[{claim, source_chain, status, votes:{for,against,abstain}, verified_where, effect_interval:{low,high,unit}, notes}]}) + a human-readable ' + IM + '/effect-sizes.md.',
      'PANEL VOTES (verbatim):\n' + JSON.stringify(votes, null, 1),
      'Read the claims files in ' + IM + '/research/claims/ for the claim bodies. status=admitted iff >= 2 of ' + PANEL_N + ' admit votes AND ' + votes.length + ' >= 2 verifiers actually reported; refuted iff >= 2 refute; otherwise status=placeholder (if fewer than 2 verifiers reported, EVERYTHING is placeholder — degraded, labeled, never blocking).',
      'MAGNITUDE RULE: fill effect_interval.low/high/unit ONLY for admitted claims whose published interval you can express in one of the engine unit conventions listed in the ENGINE_INTERVALS registry inside ' + ENGINE + ' (read its header). Direction-only claims get NO effect_interval numbers — the engine must fall back to its conservative defaults rather than inherit a scraped magnitude. effect-sizes.md gets one row per claim with votes + status + transfer note; placeholders visibly labeled `PLACEHOLDER — unverified effect size`.',
    ].join('\n\n'), { label: 'merge:effect-sizes', phase: 'Research', effort: 'medium', schema: MERGE_OUT })
  }

  const trackB1 = () => agent([
    GROUNDING,
    'TASK: estimate the engagement maturity items (the canonical item registry lives in schemas.md — IDs are minted there, THIS list is canonical over any planning doc). READ the maturity/action-plan doc named in schemas.md for item substance, ' + ROOT + '/docs/gap-analysis/calibration/calibration.json for scope-class bands, and ' + REG_TSV + ' for gap linkage.',
    'For each item: scope_class + effort_wk_p50/p90 using the Stage-2 calibration bands (same units: calibrated agent-weeks at current measured rate; named basis each), affected_gaps (gap_ids it de-risks — cross-check the register\'s maturity_items column and flag mismatches rather than silently absorbing them), w_reduction_channel (HOW it reclaims churn-waste), and lever.',
    'WRITE ' + ITEMS + ' per the schema: {"version":1,"items":[{id, name, phase, lever, effort_wk_p50, effort_wk_p90, ...}]}.',
  ].join('\n\n'), { label: 'estimate:maturity-items', phase: 'Build', effort: 'high', schema: MATURITY_OUT })

  const trackB2 = () => agent([
    GROUNDING,
    'TASK: wire the scenario engine (it ships with the plugin at ' + ENGINE + ' — do NOT rewrite it; read its module docstring, which is the contract).',
    '1. RUN `python3 ' + ENGINE + ' --self-test` and report the exit code as selfTestExit.',
    '2. AUTHOR the synthetic claims fixture ' + CLAIMS_FIXTURE + ' (2-4 synthetic admitted claims using the unit strings the engine\'s ENGINE_INTERVALS registry recognizes + 1 refuted claim) so the build track never waits on Track A.',
    '3. RUN the engine against the REAL weekly records and register but the SYNTHETIC fixture claims: `python3 ' + ENGINE + ' --config ' + CONFIG + ' --weekly ' + WEEKLY + ' --register ' + REG_TSV + ' --items ' + ITEMS + ' --claims ' + CLAIMS_FIXTURE + ' --out ' + IM + '/fixtures/scenario-fan.fixture.json` (if ' + ITEMS + ' does not exist yet because Track B1 is still running, author a 2-item synthetic items fixture beside the claims fixture and use that). Report the exit code as fixtureRunExit.',
    '4. If an admitted claim will need a unit ENGINE_INTERVALS does not know, note it — extending the registry is a deliberate, reviewed edit, never an inline hack.',
  ].join('\n\n'), { label: 'build:engine', phase: 'Build', effort: 'medium', schema: ENGINE_OUT })

  const [mergeRes, matRes, engRes] = await parallel([trackA, trackB1, trackB2])
  if (!engRes || engRes.selfTestExit !== 0 || engRes.fixtureRunExit !== 0) throw new Error('Engine self-test/fixture run failed — fix before Run phase (resume with startAtPhase 1)')
  if (!mergeRes) log('WARNING: effect-size merge returned null — engine will run in all-placeholder mode (degraded, labeled, not blocking)')
  if (matRes && matRes.unmappedItems && matRes.unmappedItems.length) log('Maturity-item flags: ' + matRes.unmappedItems.join(' | '))
}

// ---------- Phase 2: Run ----------
if (START <= 2) {
  phase('Run')
  const run = await agent([
    GROUNDING,
    'TASK: run the engine cold and produce the deliverables.',
    '1. Execute `' + ENGINE_CMD + '` against the REAL inputs. Report exit code; do not proceed past a non-zero exit — report it.',
    '2. Build ' + IM + '/fan-charts.html from ' + FAN + ' (self-contained: inline CSS/JS, no external requests). Fan charts per scenario x variant: cumulative durable output + gap-closure timeline, p10/p50/p90 bands; placeholder-derived series visually distinct and labeled.',
    '3. Write ' + IM + '/INVESTMENT-MODEL-v1.md: baseline recap (DDR/waste + per-repo gradient + the gross-vs-organic and young-repo-floor caveats from the brief — carry them, do not launder them), admitted-vs-placeholder effect-size table, scenario results per variant, maturity-investment payback framing, and a Reproduce section (exact commands).',
    'Every number must trace to an admitted effect size, the measured baseline, or carry a visible PLACEHOLDER label.',
  ].join('\n\n'), { label: 'run:engine', phase: 'Run', effort: 'medium', schema: RUN_OUT })
  if (!run || run.engineExit !== 0) throw new Error('Engine run failed (exit=' + (run && run.engineExit) + ') — fix and resume with startAtPhase 2')
  log('Engine ran clean; placeholder channels: ' + (run.placeholderChannels.length ? run.placeholderChannels.join(', ') : 'none'))
}

// ---------- Phase 3: Review + bounded fix loop ----------
const LENSES = [
  { key: 'quant', model: 'opus', prompt: 'LENS: quantitative correctness. Read ' + ENGINE + ' and the run outputs: block-bootstrap actually preserves autocorrelation (contiguous blocks >= 4 weeks, not shuffled weeks); base-case gains enter ONLY via W-reduction — any speed-up multiplier leaking into base case is a HIGH finding; magnitudes only via ENGINE_INTERVALS-registered units (no prose-scraped numbers); quantiles from the bootstrap distribution; deps DAG scheduling and variant filtering correct; seed from engagement.toml. Re-derive one scenario cell by hand from the fixture run if feasible.' },
  { key: 'claims', model: 'opus', prompt: 'LENS: claims traceability. For EVERY number in ' + IM + '/INVESTMENT-MODEL-v1.md and fan-charts.html: does it trace to (a) the measured baseline, (b) an admitted effect size in ' + CLAIMS + ' (check the votes really are >= 2/' + PANEL_N + ' admit and the claim is not on the preloaded refuted list), or (c) a visible PLACEHOLDER label? Unlabeled unverified numbers in a client deliverable are HIGH findings. Also check the baseline caveats survived into the prose.' },
  { key: 'verify', model: 'fable', prompt: 'LENS: reproducibility verifier — verify by EXECUTING. Re-run `' + ENGINE_CMD + '` COLD, twice, and diff the outputs byte-for-byte (determinism). Re-run `python3 ' + ENGINE + ' --self-test`. Confirm fan-charts.html renders from the regenerated JSON (self-contained, no external requests) and the report\'s Reproduce commands actually work as written. Any diff, self-test failure, or broken reproduce step is a HIGH finding.' },
]

const runReview = keys => parallel(LENSES.filter(l => keys.includes(l.key)).map(l => () => agent([
  GROUNDING,
  'You are reviewing the Stage-3 investment model: ' + ENGINE + ' (plugin engine, read-only), ' + IM + '/{effect-sizes.json,md, maturity-items.json, scenario-fan.json, INVESTMENT-MODEL-v1.md, fan-charts.html, research/claims/}.',
  l.prompt,
  'Return lens="' + l.key + '", verdict pass|fix, findings <= 10 (each: id like ' + l.key + '-1, severity, file, summary). verdict=fix iff any high/med finding.',
].join('\n\n'), { label: 'review:' + l.key, phase: 'Review', model: l.model, effort: 'high', schema: REVIEW_OUT })))

if (START <= 3) {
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
      REFUTED_CLAIMS,
      'TASK: fix these review findings in the Stage-3 artifacts (claims labeling, model doc, charts; engagement-side inputs only — the plugin engine is read-only, flag engine defects instead of patching them locally). If inputs change, re-run the engine and regenerate the outputs + charts so artifacts stay consistent. Never fix a traceability finding by deleting the label — fix it by tracing or downgrading to placeholder. Skip (with reason) findings you judge wrong.',
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['verify']))]
    results = (await runReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  const unresolved = failing.flatMap(r => r.findings.filter(f => f.severity !== 'low'))
  return {
    stage: 3,
    status: failing.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds,
    unresolved,
    next: 'SOFT GATE 3. Session: commit per file-contract.md, update RUN-LOG.md, present the scenario summary + admitted-vs-placeholder table + unresolved findings NAMED. Normal review, no hard stop — but placeholder-heavy results should say so in the first sentence.',
  }
}
return { stage: 3, status: 'phases-skipped-per-startAtPhase', startAtPhase: START }
