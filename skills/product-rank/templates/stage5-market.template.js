export const meta = {
  name: 'stage5-market',
  description: 'Two-tier competitive analysis: scan all catalog products (facts + cited manifests), independent claim verification with ONE bounded re-research round, one scorer per judgment dimension, deterministic ranking with an anchor-override rule; hard Gate P2, then a post-approval top-5 deep dive ending at soft Gate P3',
  whenToUse: 'Stage 5 of the product chain — run ONLY after Gate P1 approval. Default run = phases 1-4 ending at Gate P2. The deep-dive runs ONLY via args {startAtPhase: 5} after Gate P2 approval. Optional args: {startAtPhase: 1..5}.',
  phases: [
    { title: 'Scan', detail: 'catalog planner, then parallel scan researchers (3 products each) alongside a product_rank.py self-test' },
    { title: 'Verify', detail: 'independent claim-checker re-fetches >=25% of claims (stratified, >=2 per scan); ONE bounded re-research round BEFORE scoring' },
    { title: 'Score', detail: 'one scorer PER judgment dimension across ALL products (cross-comparable by construction); ttfd/density are tool-banded, never LLM-scored' },
    { title: 'Rank', detail: 'product_rank.py matrix + RANKING.md; rubric-consistency lens + adversarial double-run verifier; ends at hard Gate P2' },
    { title: 'Deepdive', detail: 'POST-APPROVAL ONLY: top-5 deep dives (approved_rank wins over rank), assembler, deliverable lens + citation spot-fetch; soft Gate P3' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Scan(+Tooling) 2=Verify 3=Score
// 4=Rank 5=Deepdive. Phases 1-4 run when START <= 4 and the script RETURNS
// at Gate P2; phase 5 runs ONLY when startAtPhase === 5 (post-approval
// relaunch). Later phases read ONLY fixed paths, so skipping is safe.
// RUNTIME TRAP: args may arrive as a JSON string — parse defensively.
const ARGS = (typeof args === 'string') ? JSON.parse(args) : args
const START = (ARGS && ARGS.startAtPhase) || 1

// ---- Fixed paths (EDIT per engagement; every path absolute and fixed) ----
const ROOT = '{{ENGAGEMENT_ROOT}}'
const ORCH = '{{ORCHESTRATION_DIR}}'
const CONTRACT = ORCH + '/file-contract.md'
const SCHEMAS = ORCH + '/schemas.md'
const SKILL = '{{PRODUCT_RANK_SKILL_DIR}}' // absolute path to .../skills/product-rank
const PROD = '{{PRODUCTS_DIR}}'
const CATALOG = PROD + '/product-catalog.tsv'
const COMP = PROD + '/competitive'
const SCORES = PROD + '/scores'
const MATRIX = PROD + '/ranking-matrix.tsv'
const SUMMARY = PROD + '/ranking-summary.json'
const RANK_PY = SKILL + '/scripts/product_rank.py'
const ANCHOR_NAME = '{{ANCHOR_PRODUCT_NAME}}' // the portfolio-anchor product's catalog name
const OVERRIDE_FACTOR = '{{OVERRIDE_FACTOR}}' // e.g. '1.10' — K in the anchor-override rule
const RANK_CMD_TAIL = ' --override-factor ' + OVERRIDE_FACTOR + ' --out ' + MATRIX + ' --summary ' + SUMMARY

const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + CONTRACT + ' (directory/naming conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (scan-manifest block, scores columns, rubrics, banding tables, ranking-matrix spec, StructuredOutput contracts)',
  '- ' + SKILL + '/references/scan-contract.md and ' + SKILL + '/references/scoring-and-ranking.md (the binding scan/score/rank rules)',
  '- ' + CATALOG + ' (the approved product catalog — product_id, name, buyer, vertical, ttfd columns)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies in StructuredOutput.',
  '{{KNOWN_TRAPS}}',
].join('\n')

// Inlined verbatim — subagents have zero skill context; never say "use skill X".
const FETCH_LADDER = [
  'FETCH-FALLBACK LADDER (inlined; you have zero skill context): try WebFetch on the primary URL once -> on failure try ONE alternate mirror (publisher landing page, DOI resolver, vendor docs page) -> then a cached/aggregator copy (archive.org, an aggregator listing). NEVER retry the same dead URL more than once; after 3 total failures for a source, record it in fetchFailures and move on — a placeholder-status claim beats a fabricated citation.',
].join('\n')

const SCAN_RULES = [
  'SCAN RULES (binding; the ranking tool parses your manifest): FACTS, NOT SCORES — you never assign 1-5 numbers. Named competitors must be credible and verifiably real (fetched page or equivalent), capped at 10 (note in prose if you hit the cap). Top profiles <= 5 with pricing from the vendor page or a dated secondary source <= 12 months old, else pricing_source "not-public". incumbency_band = highest credible band present (none|seed-indie|funded-gt5m|growth-gt50m|big-platform). Every fact carries URL + accessed date. End the file with ONE fenced `scan-manifest` JSON block exactly per schemas.md — a malformed manifest fails the ranking tool.',
].join('\n')

const PLAN_OUT = { type: 'object', required: ['productIds', 'anchorProductId', 'rowCount'], additionalProperties: false, properties: { productIds: { type: 'array', maxItems: 30, items: { type: 'string', maxLength: 10 } }, anchorProductId: { type: 'string' }, rowCount: { type: 'number' } } }
const TOOL_OUT = { type: 'object', required: ['rankSelfTest', 'notes'], additionalProperties: false, properties: { rankSelfTest: { type: 'number' }, notes: { type: 'array', maxItems: 3, items: { type: 'string', maxLength: 200 } } } }
const SCAN_OUT = { type: 'object', required: ['productIds', 'filesWritten', 'fetchFailures'], additionalProperties: false, properties: { productIds: { type: 'array', maxItems: 6, items: { type: 'string', maxLength: 10 } }, filesWritten: { type: 'number' }, fetchFailures: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 200 } } } }
const CHECKER_OUT = { type: 'object', required: ['claimsChecked', 'claimsFailed', 'reportPath', 'fixNeeded'], additionalProperties: false, properties: { claimsChecked: { type: 'number' }, claimsFailed: { type: 'number' }, reportPath: { type: 'string' }, fixNeeded: { type: 'array', maxItems: 10, items: { type: 'object', required: ['productId', 'note'], properties: { productId: { type: 'string' }, note: { type: 'string', maxLength: 200 } } } } } }
const SCORE_OUT = { type: 'object', required: ['dimension', 'rows', 'path', 'flags'], additionalProperties: false, properties: { dimension: { type: 'string' }, rows: { type: 'number' }, path: { type: 'string' }, flags: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const RANK_OUT = { type: 'object', required: ['matrixPath', 'rankExit', 'top5', 'anchorOutcome', 'notes'], additionalProperties: false, properties: { matrixPath: { type: 'string' }, rankExit: { type: 'number' }, top5: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 10 } }, anchorOutcome: { enum: ['anchor-holds', 'overturned'] }, notes: { type: 'string', maxLength: 400 } } }
const TOP5_OUT = { type: 'object', required: ['top5', 'usedApprovedRank'], additionalProperties: false, properties: { top5: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 10 } }, usedApprovedRank: { type: 'boolean' } } }
const DIVE_OUT = { type: 'object', required: ['productId', 'path', 'fetchFailures'], additionalProperties: false, properties: { productId: { type: 'string' }, path: { type: 'string' }, fetchFailures: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 200 } } } }
const ASSEMBLE_OUT = { type: 'object', required: ['path', 'sections', 'notes'], additionalProperties: false, properties: { path: { type: 'string' }, sections: { type: 'number' }, notes: { type: 'string', maxLength: 400 } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

const scanPrompt = ids => [
  GROUNDING,
  FETCH_LADDER,
  SCAN_RULES,
  'TASK: competitive scan researcher for products ' + ids.join(', ') + '. For EACH product read its catalog row (buyer, vertical, one_liner) and its evidence anchors, then research the competitive landscape with WebSearch/WebFetch: who sells to this buyer for this job today, how they price, how crowded and how funded the space is, and a market-size proxy.',
  'WRITE one file per product: ' + COMP + '/<product_id>.md — prose sections (competitors, pricing landscape, crowding, market proxy, search coverage) ending with the fenced scan-manifest JSON block per schemas.md. Scan each product INDEPENDENTLY — do not let one product\'s findings bleed into another\'s manifest.',
].join('\n\n')

const runFinalReview = (lenses, scopeDesc, fixTask) => async () => {
  const MAX_FIX_ROUNDS = 2
  const doReview = keys => parallel(lenses.filter(l => keys.includes(l.key)).map(l => () => agent([
    GROUNDING,
    scopeDesc,
    l.prompt,
    'Return lens="' + l.key + '", verdict pass|fix, findings <= 10 (each: id like ' + l.key + '-1, severity, file, summary). verdict=fix iff any high/med finding.',
  ].join('\n\n'), { label: 'review:' + l.key, phase: 'Review', model: l.model, effort: 'high', agentType: 'general-purpose', schema: REVIEW_OUT })))
  let fixRounds = 0
  let results = (await doReview(lenses.map(l => l.key))).filter(Boolean)
  let failing = results.filter(r => r.verdict === 'fix')
  while (failing.length && fixRounds < MAX_FIX_ROUNDS) {
    fixRounds++
    log('Fix round ' + fixRounds + '/' + MAX_FIX_ROUNDS + ': ' + failing.map(r => r.lens).join(', ') + ' failed')
    await agent([
      GROUNDING,
      FETCH_LADDER,
      fixTask,
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', agentType: 'general-purpose', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['verify']))]
    results = (await doReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  return { fixRounds, unresolved: failing.flatMap(r => r.findings.filter(f => f.severity !== 'low')) }
}

// ============================ PART 1: phases 1-4 -> Gate P2 ============================
if (START <= 4) {
  // ---------- Phase 1: Scan (parallel with the tool self-test) ----------
  phase('Scan')
  const planner = await agent([
    GROUNDING,
    'TASK: catalog planner. READ ' + CATALOG + ' and return the full ordered product_id list, the row count, and anchorProductId = the product_id of the row whose name best matches "' + ANCHOR_NAME + '". No other work.',
  ].join('\n\n'), { label: 'plan:catalog', phase: 'Scan', model: 'sonnet', effort: 'low', schema: PLAN_OUT })
  if (!planner || !planner.productIds || !planner.productIds.length) throw new Error('Catalog planner failed — is ' + CATALOG + ' present and committed (Gate P1)?')
  const productIds = planner.productIds
  const anchorId = planner.anchorProductId
  log('Scanning ' + productIds.length + ' products; anchor = ' + anchorId)
  const RANK_CMD = 'python3 ' + RANK_PY + ' ' + CATALOG + ' ' + SCORES + ' ' + COMP + ' --anchor ' + anchorId + RANK_CMD_TAIL

  const chunks = []
  for (let i = 0; i < productIds.length; i += 3) chunks.push(productIds.slice(i, i + 3))

  if (START <= 1) {
    const toolsmith = () => agent([
      GROUNDING,
      'TASK: verify the shipped ranking tool (it ships with the product-rank skill — verify, do NOT rebuild): RUN `python3 ' + RANK_PY + ' --self-test` and report the exit code.',
    ].join('\n\n'), { label: 'tool:rank-selftest', phase: 'Scan', effort: 'low', schema: TOOL_OUT })
    const scanners = chunks.map(ids => () => agent(scanPrompt(ids), { label: 'scan:' + ids.join('+'), phase: 'Scan', model: 'sonnet', effort: 'medium', agentType: 'general-purpose', schema: SCAN_OUT }))
    const [toolRes] = await parallel([toolsmith, ...scanners])
    if (!toolRes || toolRes.rankSelfTest !== 0) throw new Error('product_rank.py self-test failed — fix the environment before scoring (scans are on disk; resume with startAtPhase 2)')
  }

  // ---------- Phase 2: Verify scans (ONE re-research round BEFORE scoring) ----------
  if (START <= 2) {
    phase('Verify')
    const check = await agent([
      GROUNDING,
      FETCH_LADDER,
      'TASK: independent claim-checker. READ every scan file in ' + COMP + '/ and RE-FETCH >= 25% of the named-competitor and pricing claims, stratified so EVERY scan file gets at least 2 claims checked (prioritize: pricing figures, incumbency_band-determining competitors, market-size proxies). A claim fails if the cited URL does not support it, the competitor is not credibly real, pricing is misquoted/undated, or the manifest misstates what the prose found.',
      'WRITE ' + COMP + '/verification.md (what was checked, per-claim pass/fail, per-file verdict). Return fixNeeded = the products whose scans need re-research (be specific in each note).',
    ].join('\n\n'), { label: 'verify:claims', phase: 'Verify', model: 'opus', effort: 'high', agentType: 'general-purpose', schema: CHECKER_OUT })
    if (check && check.fixNeeded && check.fixNeeded.length) {
      log('Re-research round: ' + check.fixNeeded.map(f => f.productId).join(', '))
      await parallel(check.fixNeeded.map(f => () => agent([
        scanPrompt([f.productId]),
        'THIS IS A RE-RESEARCH FIX (one round only — it happens BEFORE scoring, never after). The claim-checker found: ' + f.note + '. Overwrite ' + COMP + '/' + f.productId + '.md fixing exactly these defects — re-verify every claim you keep, drop claims you cannot re-source (a smaller honest manifest beats a padded one).',
      ].join('\n\n'), { label: 'rescan:' + f.productId, phase: 'Verify', model: 'sonnet', effort: 'medium', agentType: 'general-purpose', schema: SCAN_OUT })))
    } else {
      log('Claim-checker: no re-research needed (' + (check ? check.claimsChecked + ' claims checked, ' + check.claimsFailed + ' failed' : 'checker returned null — proceeding, scorers must weigh uncited claims skeptically') + ')')
    }
  }

  // ---------- Phase 3: Score (ONE scorer PER DIMENSION across ALL products) ----------
  if (START <= 3) {
    phase('Score')
    const DIMS = [
      { dim: 'revenue', extra: 'Ground each score in the scan pricing landscape + the catalog monetization_today column. {{REVENUE_CONTEXT}}' },
      { dim: 'moat', extra: 'Ground each score in what the scans show incumbents ALREADY ship (a capability incumbents ship as a feature caps moat at 1-2) and in what the evidence shows is proprietary (data, graph, vertical workflow). {{MOAT_CONTEXT}}' },
      { dim: 'founder', extra: 'Founder-capacity / compliance fit. {{FOUNDER_CONTEXT}}' },
      { dim: 'synergy', extra: 'The portfolio anchor is "' + ANCHOR_NAME + '" (locked). Score synergy toward the WHOLE candidate set, anchor first: shared data flows, shared buyer, shared components (use component_ids overlaps in the catalog). {{SYNERGY_CONTEXT}}' },
    ]
    const scored = await parallel(DIMS.map(d => () => agent([
      GROUNDING,
      'TASK: you are the SINGLE ' + d.dim + ' scorer — every product\'s ' + d.dim + ' score comes from you, so scores are cross-comparable by construction. READ the catalog, EVERY scan file in ' + COMP + '/ (and ' + COMP + '/verification.md — down-weight claims that failed checking), then score ALL products on the ' + d.dim + ' rubric.',
      d.extra,
      'DIMENSION-LEAKAGE TRAP: ttfd (build state) and density (crowding) are tool-banded dimensions computed by product_rank.py — reasoning like "not built yet" or "crowded space" inside YOUR rationale double-counts them and is a review finding. Score ONLY your dimension.',
      'WRITE ' + SCORES + '/' + d.dim + '.tsv per the scores spec: every catalog product exactly once; integer 1-5; rubric_anchor = the VERBATIM anchor label you are invoking; evidence_refs non-empty (scan-file anchors, catalog fields, repo paths). An unanchored or evidence-free row is a validator failure downstream.',
    ].join('\n\n'), { label: 'score:' + d.dim, phase: 'Score', model: 'opus', effort: 'high', schema: SCORE_OUT })))
    const missing = DIMS.filter((d, i) => !scored[i]).map(d => d.dim)
    if (missing.length) throw new Error('Scorer(s) returned null: ' + missing.join(', ') + ' — re-run with startAtPhase 3')
  }

  // ---------- Phase 4: Rank + review (ends at hard Gate P2) ----------
  phase('Rank')
  const rank = await agent([
    GROUNDING,
    'TASK: ranker. RUN `' + RANK_CMD + ' --self-check` (config-locked default weights; --self-check verifies double-run byte-identity). Do not proceed past a non-zero exit — report it with the violation list.',
    'Then WRITE ' + PROD + '/RANKING.md from ' + SUMMARY + ' + the matrix: the full ranked table (numbers copied EXACTLY — the session greps them against the matrix), the anchor outcome stated explicitly (anchor holds / overturned, with the ' + OVERRIDE_FACTOR + 'x + s_ttfd arithmetic shown), per-product 2-3 sentence rationale citing the dimension scores, the weight table, and a "Re-rank" section (exact --weights re-run command; note that approved_rank edits survive re-runs).',
  ].join('\n\n'), { label: 'rank:matrix', phase: 'Rank', effort: 'medium', schema: RANK_OUT })
  if (!rank || rank.rankExit !== 0) throw new Error('product_rank.py failed (exit=' + (rank && rank.rankExit) + ') — fix scores/manifests and re-run with startAtPhase 4')
  log('Ranked: anchor ' + rank.anchorOutcome + '; top5 ' + rank.top5.join(', '))

  const RANK_LENSES = [
    { key: 'rubric-consistency', model: 'opus', prompt: 'LENS: rubric consistency. For EVERY row of the four scores TSVs: does the rubric_anchor actually match the cited evidence (fetch/read the evidence_refs for at least the top-8 composite products + any score of 5 or 1), are same-dimension scores mutually consistent (product X at 4 while a strictly-weaker Y sits at 5 is a finding), did any scorer leak a dimension into another (build-state/ttfd or crowding/density reasoning inside revenue/moat rationales — the dimension-leakage trap), and do verification.md failures show up as down-weighted rather than laundered into scores?' },
    { key: 'verify', model: 'fable', prompt: 'LENS: adversarial verifier — verify by EXECUTING. (1) RUN `python3 ' + RANK_PY + ' --self-test`, then the real invocation TWICE (into scratch copies) and diff byte-for-byte — any nondeterminism is a HIGH finding. (2) HAND-RECOMPUTE the composite for THREE products (the anchor, the top challenger, one mid-table row) from the scores TSVs + banding tables + weights, and check the anchor-override arithmetic (composite >= ' + OVERRIDE_FACTOR + ' x anchor AND s_ttfd >= anchor s_ttfd) yourself. (3) Check matrix row count == catalog row count and every RANKING.md number greps back to the matrix. (4) Recompute s_density for two products straight from their scan-manifest JSON per the banding table.' },
  ]
  const rev = await runFinalReview(
    RANK_LENSES,
    'You are reviewing the Stage-5 scan/score/rank artifacts: ' + COMP + '/, ' + SCORES + '/, ' + MATRIX + ', ' + SUMMARY + ', RANKING.md.',
    'TASK: fix these review findings in the Stage-5 artifacts (scores TSVs, scan files, RANKING.md). A score change requires re-running `' + RANK_CMD + '` and updating RANKING.md numbers to grep-match. Never fix a consistency finding by deleting evidence — fix the score or the evidence. Skip (with reason) findings you judge wrong.'
  )()
  return {
    stage: 5,
    part: 'scan-score-rank',
    status: rev.unresolved.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds: rev.fixRounds,
    unresolved: rev.unresolved,
    anchorOutcome: rank.anchorOutcome,
    top5: rank.top5,
    next: 'Session: run the session-level checks, commit per file-contract.md, update RUN-LOG.md, present the Gate-P2 summary (matrix + RANKING.md roll-up + anchor outcome + claim-checker stats; weights adjustable via a cheap product_rank.py --weights re-run; the user may pin approved_rank 1-5 in the matrix — re-runs carry those cells over, never clobber), then END TURN. The deep-dive runs ONLY via a new call with args {startAtPhase: 5} after approval.',
  }
}

// ============================ PART 2: phase 5 (Deepdive) — POST GATE-P2 ONLY ============================
phase('Deepdive')
const reader = await agent([
  GROUNDING,
  'TASK: top-5 reader. READ ' + MATRIX + '. If ANY approved_rank cell is non-blank, top5 = the products with approved_rank 1-5 in that order (usedApprovedRank=true); otherwise top5 = rank 1-5 (usedApprovedRank=false). Return them. No other work.',
].join('\n\n'), { label: 'plan:top5', phase: 'Deepdive', model: 'sonnet', effort: 'low', schema: TOP5_OUT })
if (!reader || !reader.top5 || reader.top5.length !== 5) throw new Error('Top-5 reader failed — is ' + MATRIX + ' present with >= 5 ranked rows?')
log('Deep-diving ' + reader.top5.join(', ') + (reader.usedApprovedRank ? ' (user-pinned approved_rank)' : ' (matrix rank 1-5)'))

await parallel(reader.top5.map(id => () => agent([
  GROUNDING,
  FETCH_LADDER,
  'TASK: deep-dive researcher for ' + id + '. START from its catalog row, its scan ' + COMP + '/' + id + '.md (+ verification.md), its ttfd cells, and its ranking-matrix row. Then go DEEPER with WebSearch/WebFetch:',
  '- Competitor teardowns: the top 3-5 competitors from the scan-manifest, each with FETCHED current pricing (vendor page preferred; every figure cited URL + accessed date), packaging, target buyer, and where they are weak for OUR buyer.',
  '- Wedge & positioning: the specific underserved job/segment this product wins first, and why the portfolio evidence (cite repo paths / catalog fields) supports it.',
  '- GTM under BOTH variants: A ({{VARIANT_A_DESC}}) and B ({{VARIANT_B_DESC}}) — channel, first-10-customers motion, pricing posture vs the fetched comparables.',
  '- 1-year revenue path: month-by-month narrative grounded in the ttfd cells (first dollar cannot precede ttfd_wk_p50 without saying exactly what pre-sells) and the fetched pricing comparables. Label any assumption that does not trace to a fetched price or the catalog: `ASSUMPTION`.',
  'WRITE ' + PROD + '/deepdive/' + id + '.md with exactly those four sections. Facts carry URL + accessed date; the adversarial verifier re-fetches citations.',
].join('\n\n'), { label: 'dive:' + id, phase: 'Deepdive', model: 'opus', effort: 'high', agentType: 'general-purpose', schema: DIVE_OUT })))

const asm = await agent([
  GROUNDING,
  'TASK: assembler. WRITE ' + PROD + '/PRODUCT-RANKING-v1.md — the final client deliverable: (1) method recap (mining -> catalog -> two-tier research -> 6-dimension rank; weights; anchor-override rule; TTFD from the gap register, no new estimation); (2) catalog summary table; (3) the ranking matrix verbatim + anchor outcome from RANKING.md; (4) one section per top-5 product distilled from ' + PROD + '/deepdive/ (teardown highlights, wedge, variant A/B GTM, 1-yr revenue path — keep ASSUMPTION labels intact); (5) decision recommendation + what would change it (weight sensitivity, approved_rank mechanism); (6) Reproduce section (exact tool commands). Every number must trace to the matrix, the catalog, or a cited fetch — copy numbers EXACTLY, the session greps them.',
].join('\n\n'), { label: 'assemble:deliverable', phase: 'Deepdive', effort: 'medium', schema: ASSEMBLE_OUT })
if (!asm) throw new Error('Assembler returned null — re-run with startAtPhase 5 (deep-dives are on disk)')

const DIVE_LENSES = [
  { key: 'deliverable', model: 'opus', prompt: 'LENS: deliverable coherence. Read PRODUCT-RANKING-v1.md end-to-end as the client would: every number matches ranking-matrix.tsv / product-catalog.tsv exactly; the anchor outcome and override arithmetic are stated; each top-5 section faithfully distills its deepdive file (no invented facts, no dropped ASSUMPTION labels); revenue paths respect ttfd; the recommendation follows from the matrix rather than vibes; Reproduce commands are correct as written.' },
  { key: 'verify', model: 'fable', prompt: 'LENS: adversarial citation verifier — verify by EXECUTING. (1) SPOT-RE-FETCH >= 10 cited URLs across the five deepdive files, stratified so every file gets >= 2 and EVERY pricing figure used in a 1-yr revenue path is among them; a citation that does not support its claim is a HIGH finding. (2) RUN the ranking tool twice into scratch copies and diff — the committed matrix must be reproducible byte-for-byte (modulo approved_rank carry-over). (3) Grep 5 numbers from PRODUCT-RANKING-v1.md back to the matrix/catalog yourself.' },
]
const rev5 = await runFinalReview(
  DIVE_LENSES,
  'You are reviewing the Stage-5 deep-dive deliverables: ' + PROD + '/deepdive/*.md and ' + PROD + '/PRODUCT-RANKING-v1.md (against ' + MATRIX + ', ' + CATALOG + ', ' + SUMMARY + ').',
  'TASK: fix these review findings in the deep-dive artifacts (deepdive files, PRODUCT-RANKING-v1.md). A citation finding is fixed by re-sourcing or by downgrading the claim to a labeled ASSUMPTION — never by deleting the label. Numbers must keep grep-matching the matrix/catalog. Skip (with reason) findings you judge wrong.'
)()
return {
  stage: 5,
  part: 'deepdive',
  status: rev5.unresolved.length ? 'completed-with-unresolved-findings' : 'clean',
  fixRounds: rev5.fixRounds,
  unresolved: rev5.unresolved,
  next: 'Session: commit per file-contract.md, update RUN-LOG.md, present the Gate-P3 (soft) summary and send PRODUCT-RANKING-v1.md to the user. Normal review, no hard stop.',
}
