export const meta = {
  name: 'stage1-spec',
  description: 'Target spec from aspirational source material: dual independent transcription + reconciliation, section writers with machine-readable component manifests, assembly into a canonical component registry, adversarial review',
  whenToUse: 'Stage 1 of the spec->gap->invest chain. Run ONLY per the handoff protocol in HANDOFF.md (copy-paste kickoff prompt). Optional args: {startAtPhase: 1|2|3|4}.',
  phases: [
    { title: 'Ground', detail: 'repo scouts + 2 independent transcribers + reconciler (IDs minted ONCE here)' },
    { title: 'Write', detail: 'section writers, each ending in a fenced component-manifest JSON block' },
    { title: 'Assemble', detail: 'TARGET-SPEC-v1.md + component-registry.json + DECISIONS.md' },
    { title: 'Review', detail: 'review lenses + ONE executing invariant verifier; fix loop bounded at 2' },
  ],
}

// Phase numbers for args.startAtPhase: 1=Ground 2=Write 3=Assemble 4=Review.
// Later phases read ONLY fixed paths (file-contract.md), so skipping
// completed phases is safe after a session death: check which fixed-path
// outputs exist, start at the first incomplete phase.
//
// RUNTIME TRAP: args may arrive as a JSON string depending on the harness —
// parse defensively or startAtPhase is silently ignored.
const ARGS = (typeof args === 'string') ? JSON.parse(args) : args
const START = (ARGS && ARGS.startAtPhase) || 1

// ---- Fixed paths (fill the {{...}} slots; every path absolute — subagent ----
// ---- cwd is not guaranteed — and fixed: never timestamped, never renamed) ----
const ROOT = '{{ENGAGEMENT_ROOT}}'                    // analysis-repo root (contains engagement.toml)
const ORCH = '{{ORCHESTRATION_DIR}}'                  // e.g. ROOT + '/docs/orchestration'
const BRIEF = ORCH + '/grounding/current-state-brief.md' // verified current-state map (write it BEFORE stage 1)
const CONTRACT = ORCH + '/file-contract.md'
const SCHEMAS = ORCH + '/schemas.md'
const SPEC = ROOT + '/docs/spec'                      // EDIT if file-contract.md says otherwise
const CHECKLIST = SPEC + '/grounding/aspirational-component-checklist.md'
const REGISTRY = '{{REGISTRY_PATH}}'                  // e.g. SPEC + '/component-registry.json'

// Aspirational source material: architecture diagrams/images, pitch decks,
// aspirational docs. EVERY item is transcribed by BOTH transcribers.
const SOURCES = [
  '{{ASPIRATIONAL_SOURCE_1}}', // e.g. ROOT + '/docs/architecture/platform-layers.jpg'
  '{{ASPIRATIONAL_SOURCE_2}}', // add/remove lines as needed
]

// Product repos under analysis (names + paths from engagement.toml [[repos]]).
const REPOS = [
  { name: '{{REPO_1_NAME}}', path: '{{REPO_1_PATH}}' },
  { name: '{{REPO_2_NAME}}', path: '{{REPO_2_PATH}}' },
]

const GROUNDING = [
  'You are one agent in a multi-agent workflow and start with ZERO context. Ground yourself first — READ these files before doing anything else:',
  '- ' + BRIEF + ' (verified current-state capability map; trust it over any dated docs — it contains Known Traps corrections you must not re-introduce)',
  '- ' + CONTRACT + ' (directory/naming/ID conventions; your output paths are fixed by it)',
  '- ' + SCHEMAS + ' (output schemas incl. the component-manifest entry shape)',
  'ARTIFACT-TO-FILE RULE: write ALL substantive output to the exact file path(s) named below (overwrite in place, never rename).',
  'STRUCTUREDOUTPUT RULE: your StructuredOutput reply must be <= 2KB (2000 bytes) — counts, paths, IDs, and at most 5 short findings. NEVER put document bodies in StructuredOutput.',
  // OVERLAY SLOT: inline the engagement's verbatim known-trap corrections
  // here (private per-engagement overlay; paraphrase drifts — quote them).
  '{{KNOWN_TRAPS}}',
].join('\n')

// OVERLAY SLOT: user-approved decisions the spec must be designed WITHIN —
// build path, commercial anchor, capacity model, target scale, variant
// strategy. Quote them verbatim with the approval date.
const DECISIONS_LOCKED = [
  'LOCKED DECISIONS (user-approved {{APPROVAL_DATE}} — do not relitigate, design within them):',
  '{{LOCKED_DECISIONS}}',
].join('\n')

const SCOUT_OUT = { type: 'object', required: ['path', 'componentCount', 'summary'], additionalProperties: false, properties: { path: { type: 'string' }, componentCount: { type: 'number' }, summary: { type: 'string', maxLength: 1000 } } }
const TRANSCRIBE_OUT = { type: 'object', required: ['path', 'itemCount', 'ambiguities'], additionalProperties: false, properties: { path: { type: 'string' }, itemCount: { type: 'number' }, ambiguities: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 200 } } } }
const RECONCILE_OUT = { type: 'object', required: ['path', 'componentIds', 'discrepancies'], additionalProperties: false, properties: { path: { type: 'string' }, componentIds: { type: 'array', items: { type: 'string' } }, discrepancies: { type: 'array', maxItems: 5, items: { type: 'object', required: ['id', 'note'], properties: { id: { type: 'string' }, note: { type: 'string', maxLength: 200 } } } } } }
const WRITER_OUT = { type: 'object', required: ['sectionId', 'path', 'componentIds', 'descopedIds', 'openQuestions'], additionalProperties: false, properties: { sectionId: { type: 'string' }, path: { type: 'string' }, componentIds: { type: 'array', items: { type: 'string' } }, descopedIds: { type: 'array', items: { type: 'string' } }, openQuestions: { type: 'array', maxItems: 3, items: { type: 'string', maxLength: 300 } } } }
const ASSEMBLE_OUT = { type: 'object', required: ['specPath', 'registryPath', 'componentCount', 'descopedCount', 'anomalies'], additionalProperties: false, properties: { specPath: { type: 'string' }, registryPath: { type: 'string' }, componentCount: { type: 'number' }, descopedCount: { type: 'number' }, anomalies: { type: 'array', maxItems: 5, items: { type: 'string', maxLength: 250 } } } }
const REVIEW_OUT = { type: 'object', required: ['lens', 'verdict', 'findings'], additionalProperties: false, properties: { lens: { type: 'string' }, verdict: { enum: ['pass', 'fix'] }, findings: { type: 'array', maxItems: 10, items: { type: 'object', required: ['id', 'severity', 'file', 'summary'], properties: { id: { type: 'string' }, severity: { enum: ['high', 'med', 'low'] }, file: { type: 'string' }, summary: { type: 'string', maxLength: 300 } } } } } }
const FIX_OUT = { type: 'object', required: ['fixed', 'skipped', 'notes'], additionalProperties: false, properties: { fixed: { type: 'array', items: { type: 'string' } }, skipped: { type: 'array', items: { type: 'string' } }, notes: { type: 'string', maxLength: 400 } } }

// ---------- Phase 1: Ground ----------
// DUAL-TRANSCRIBER RATIONALE: one transcriber silently drops or misreads
// items and nobody notices — the registry is the FK universe for every later
// stage, so an omission here is invisible forever. Two independent
// transcriptions + a diffing reconciler convert silent omissions into visible
// discrepancies that get adjudicated against the source.
if (START <= 1) {
  phase('Ground')
  const scouts = REPOS.map(r => () => agent([
    GROUNDING,
    'TASK: capability inventory for repo `' + r.name + '` at ' + r.path + '.',
    'START FROM the current-state brief (' + BRIEF + ') — VERIFY and DEEPEN its claims about this repo against the actual code, not re-explore cold. Where you confirm a claim, cite the file path; where you find it wrong or incomplete, say so explicitly and cite the code that proves it.',
    'Cover: services/functions (names/purposes, grouped), DB surface (key tables, migrations count), workers/schedulers/queues, external integrations, UI surfaces, tenancy/auth model, tests/CI.',
    'WRITE the inventory to ' + SPEC + '/grounding/' + r.name + '-capability-inventory.md (structure per file-contract.md). componentCount = number of distinct capability entries you catalogued.',
  ].join('\n\n'), { label: 'scout:' + r.name, phase: 'Ground', model: 'sonnet', effort: 'low', schema: SCOUT_OUT }))

  const transcribers = ['a', 'b'].map(t => () => agent([
    GROUNDING,
    'TASK: independent aspirational-architecture transcription (copy ' + t.toUpperCase() + ' of 2 — another agent does the same job independently; a reconciler will diff you against each other, so completeness beats brevity).',
    'READ every source with the Read tool: ' + SOURCES.join(', ') + '.',
    'Transcribe EVERY component the sources show: every box, sub-box, labeled technology, arrow/flow, and feature bullet. For each item record: verbatim label, layer/grouping, parent grouping, and any technology named. Do NOT assign component IDs (the reconciler does), do NOT right-size, do NOT editorialize — this is transcription.',
    'List anything unreadable/uncertain in `ambiguities` rather than guessing silently.',
    'WRITE to ' + SPEC + '/grounding/aspirational-checklist-' + t + '.md.',
  ].join('\n\n'), { label: 'transcribe:' + t, phase: 'Ground', effort: 'medium', schema: TRANSCRIBE_OUT }))

  await parallel([...scouts, ...transcribers])

  const rec = await agent([
    GROUNDING,
    'TASK: reconcile the two independent transcriptions into the canonical component checklist — the ID universe every downstream stage FK-joins on.',
    'READ ' + SPEC + '/grounding/aspirational-checklist-a.md and ' + SPEC + '/grounding/aspirational-checklist-b.md. Diff them: items in one but not the other, label disagreements, layer disagreements. Where they disagree, re-read the sources yourself (' + SOURCES.join(', ') + ') and adjudicate; record every adjudication in a Discrepancies section.',
    'Assign each merged component: an ID per file-contract.md (`L<layer>-<AREA>-<nn>`), a platform tag, and an owning section from the section list in schemas.md. Every component gets exactly ONE owning section.',
    'IDs are minted ONCE here and never renumbered — later exclusions leave holes.',
    'WRITE the checklist (one table row per component: id, verbatim label, layer, platform, section, aspirational tech, notes) to ' + CHECKLIST + '.',
  ].join('\n\n'), { label: 'reconcile:checklist', phase: 'Ground', effort: 'medium', schema: RECONCILE_OUT })
  if (!rec) throw new Error('Reconciler returned null — re-run with startAtPhase 1')
  log('Ground complete: ' + rec.componentIds.length + ' components, ' + rec.discrepancies.length + ' transcription discrepancies adjudicated')
}

// ---------- Phase 2: Write ----------
// One writer per section; each owns a disjoint slice of the checklist.
// EDIT the section list per engagement (generic defaults below). Keep the
// last section as the variant delta matrix when the spec compares GTM
// variants (it owns NO components).
const SECTIONS = [
  { id: 'S1', file: 'S1-ingestion-data-platform.md', scope: 'EDIT: data sources, ingestion, data platform layers. Right-size DOWN by default: platform-native storage first; any heavier choice must name the managed service and a scale_trigger.' },
  { id: 'S2', file: 'S2-core-domain.md', scope: 'EDIT: the core domain/intelligence layer — usually the commercial anchor, so this is the DEEPEST section.' },
  { id: 'S3', file: 'S3-execution-surfaces.md', scope: 'EDIT: user-facing execution surfaces (apps, workflows, integrations). Spec consolidation and hand-off contracts, not expansion.' },
  { id: 'S4', file: 'S4-foundation-tenancy.md', scope: 'EDIT: foundation, tenancy, compliance, CI/CD, observability. Managed-service answers only at the target scale.' },
  { id: 'S5', file: 'S5-variant-delta-matrix.md', scope: 'The variant delta matrix: for every component where the GTM variants differ, one row: component id, per-variant delta, cost-of-keeping-both. This section owns NO components (empty component-manifest block) — variant tags live on the components themselves.' },
]

if (START <= 2) {
  phase('Write')
  await parallel(SECTIONS.map(s => () => agent([
    GROUNDING,
    DECISIONS_LOCKED,
    'TASK: write target-spec section ' + s.id + ' to ' + SPEC + '/sections/' + s.file + '.',
    'SCOPE: ' + s.scope,
    'INPUTS (read all): the reconciled checklist ' + CHECKLIST + ' (spec every component whose section column = ' + s.id + ' — that set is your contract), the capability inventories in ' + SPEC + '/grounding/, and the current-state brief.',
    'For EVERY owned checklist component decide: specced (with a sizing_choice right for the locked target scale) or descoped (with rationale). Tag every component with its variant.',
    'Structure: current state (cite code paths from the inventories) -> target design -> build increments -> explicit descope list. Keep prose tight; decisions over description.',
    'END the file with a fenced code block tagged `component-manifest` containing the JSON array of component entries per schemas.md. MANIFEST-CARRIES-TRUTH RULE: prose is for humans, manifests are for machines — a component missing from the manifest does not exist, no matter what the prose says.',
  ].join('\n\n'), { label: 'write:' + s.id, phase: 'Write', effort: 'high', schema: WRITER_OUT })))
}

// ---------- Phase 3: Assemble ----------
if (START <= 3) {
  phase('Assemble')
  const asm = await agent([
    GROUNDING,
    DECISIONS_LOCKED,
    'TASK: assemble the Stage-1 deliverables from the section files in ' + SPEC + '/sections/.',
    '1. Extract every `component-manifest` block, concatenate, sort by id, validate against the checklist ' + CHECKLIST + ' (every checklist ID present exactly once; the delta-matrix section contributes none). Write ' + REGISTRY + ' as {"version":1,"components":[...]}. Report (do not silently fix) anomalies: missing IDs, duplicates, IDs not in the checklist, missing descope_rationale/scale_trigger fields.',
    '2. Write ' + SPEC + '/TARGET-SPEC-v1.md: executive summary (1 page), the locked decisions, per-section summaries linking to sections/, the descope list, and the registry stats table.',
    '3. Write ' + SPEC + '/DECISIONS.md: every right-sizing call (aspirational_counterpart -> sizing_choice + scale_trigger), every descope (+rationale), every variant call — formatted as a decision table the session can turn into a one-page Gate-1 summary.',
  ].join('\n\n'), { label: 'assemble:spec', phase: 'Assemble', effort: 'medium', schema: ASSEMBLE_OUT })
  if (!asm) throw new Error('Assembler returned null — re-run with startAtPhase 3')
  log('Assembled: ' + asm.componentCount + ' components (' + asm.descopedCount + ' descoped), anomalies: ' + (asm.anomalies.length ? asm.anomalies.join(' | ') : 'none'))
}

// ---------- Phase 4: Review + bounded fix loop ----------
// Lens defaults are generic — EDIT prompts to the engagement, keep the
// shape: each lens a DIFFERENT angle (never N copies), plus exactly ONE
// top-tier adversarial verifier that verifies by EXECUTING/checking.
const LENSES = [
  { key: 'rightsizing', model: 'opus', prompt: 'LENS: right-sizing / over-engineering, WITH KILL AUTHORITY. Hunt anything not defensible at the locked target scale and capacity model: infra with ops burden, components whose scale_trigger is hand-waved, "future-proofing" that is really the aspirational diagram leaking through. A finding = a named component + why it dies or shrinks. Verify descopes too: is anything descoped that the phase-1 commercial anchor actually needs?' },
  { key: 'commercial', model: 'opus', prompt: 'LENS: commercial coherence. Does the spec sequence the locked commercial anchor first-class? Are variant tags consistent, and is the variant delta matrix a real decision matrix (component-by-component deltas + costs) rather than prose? Would a buyer recognize a sellable product boundary?' },
  { key: 'buildability', model: 'opus', prompt: 'LENS: incremental buildability. Every build increment must be executable alongside the live estate per the locked build path: no flag-day migrations, no component that requires replatforming to exist, existing hand-off contracts preserved.' },
  { key: 'source-coverage', model: 'opus', prompt: 'LENS: source-coverage recheck. RE-READ the aspirational sources with the Read tool (' + SOURCES.join(', ') + ') and check the FINAL ' + REGISTRY + ' against them directly — you are the catch for anything BOTH transcribers missed or the reconciler dropped. Every visible box/label/flow must map to a registry component (specced or descoped) or be flagged.' },
  { key: 'invariants', model: 'fable', prompt: 'LENS: mechanical invariants (adversarial verifier — verify by CHECKING with actual commands/reads, not by reading prose). (1) every ID in ' + CHECKLIST + ' appears in ' + REGISTRY + ' exactly once, status specced or descoped; (2) every descoped entry has descope_rationale; (3) every non-default sizing_choice names a managed service AND a concrete scale_trigger; (4) every entry has a variant tag; (5) every spec_anchor resolves to an existing file+heading; (6) the registry JSON parses and is sorted by id. Report each violated invariant with the offending IDs.' },
]

const runReview = keys => parallel(LENSES.filter(l => keys.includes(l.key)).map(l => () => agent([
  GROUNDING,
  DECISIONS_LOCKED,
  'You are reviewing the assembled Stage-1 spec: ' + SPEC + '/TARGET-SPEC-v1.md, sections/, ' + REGISTRY + ', DECISIONS.md.',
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
      DECISIONS_LOCKED,
      'TASK: fix these review findings in the Stage-1 spec files (sections/, TARGET-SPEC-v1.md, ' + REGISTRY + ', DECISIONS.md). Edit in place; keep component IDs stable; if you change a manifest entry, update the registry to match. Skip (with reason) findings you judge wrong rather than force a bad edit.',
      'FINDINGS:\n' + JSON.stringify(failing.flatMap(r => r.findings), null, 1),
    ].join('\n\n'), { label: 'fix:round' + fixRounds, phase: 'Review', effort: 'medium', schema: FIX_OUT })
    const rerunKeys = [...new Set(failing.map(r => r.lens).concat(['invariants']))]
    results = (await runReview(rerunKeys)).filter(Boolean)
    failing = results.filter(r => r.verdict === 'fix')
  }
  const unresolved = failing.flatMap(r => r.findings.filter(f => f.severity !== 'low'))
  return {
    stage: 1,
    status: failing.length ? 'completed-with-unresolved-findings' : 'clean',
    fixRounds,
    unresolved,
    next: 'HARD GATE 1. Session: commit per file-contract.md (explicit paths, never git add -A), update RUN-LOG.md, present the Gate-1 one-page decision summary from ' + SPEC + '/DECISIONS.md (unresolved findings NAMED), then END TURN and wait for explicit user approval. Silence is not approval. Do NOT start stage 2.',
  }
}
return { stage: 1, status: 'phases-skipped-per-startAtPhase', startAtPhase: START }
