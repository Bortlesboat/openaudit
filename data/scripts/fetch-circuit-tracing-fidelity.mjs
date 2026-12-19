#!/usr/bin/env node
// Writes data/extracted/methods/openaudit-circuit-tracing.json from the run outputs in
// data/scripts/circuit-tracing/runs (git ignores them; their sha256 go in source.inputs).
//
// Substitution KL and the graph scores are read from each run's summary files. A few values are
// still a draft table (DRAFT below).
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const RUNS = join(ROOT, 'data', 'scripts', 'circuit-tracing', 'runs');
const OUT = join(ROOT, 'data', 'extracted', 'methods', 'openaudit-circuit-tracing.json');
const EVAL = 'circuit-tracing-fidelity';
const VERSION = '2026-12';
const CODE = 'https://github.com/decoderesearch/openaudit/tree/main/data/scripts/circuit-tracing';
const SUBJECT = 'google/gemma-2-2b';
const DATA = 'monology/pile-uncopyrighted';

const inputs = {};
function summary(rel) {
  const path = join(RUNS, rel, 'summary.json');
  if (!existsSync(path)) return null;
  const buf = readFileSync(path);
  inputs[relative(RUNS, path)] = createHash('sha256').update(buf).digest('hex');
  // Python writes NaN for the single-layer means that this mode skips.
  const s = JSON.parse(buf.toString().replace(/\bNaN\b/g, "null")).substitution;
  return { kl: s.kl_all_layers, top1: s.top1_all_layers };
}

const r3 = (x) => (x == null || Number.isNaN(x) ? undefined : Math.round(x * 1000) / 1000);

// Run dirs of each variant. Neuron variants use the fixed-scale fits (neuron-fits-k64-fixed):
// their FineWeb KL is not run yet.
const KL = {
  plt: { pile: 'kl-eb/pile/plt', lorsa: 'kl-eb/pile/lorsa-plt', fw: 'kl-eb/fineweb/plt', fwLorsa: 'kl-eb/fineweb/lorsa-plt' },
  'skip-plt': { pile: 'kl-eb/pile/skiptc', lorsa: 'kl-eb/pile/lorsa-skiptc', fw: 'kl-eb/fineweb/skiptc', fwLorsa: 'kl-eb/fineweb/lorsa-skiptc' },
  clt: { pile: 'kl-eb/pile/clt', lorsa: 'kl-eb/pile/lorsa-clt', fw: 'kl-eb/fineweb/clt', fwLorsa: 'kl-eb/fineweb/lorsa-clt' },
  neurons: { pile: 'kl-fixed/neurons', lorsa: 'kl-fixed/lorsa-neurons' },
  'neurons-recon': { pile: 'kl-fixed/neurons-recon', lorsa: 'kl-fixed/lorsa-neurons-recon' },
  'neurons-skip': { pile: 'kl-fixed/neurons-skip', lorsa: 'kl-fixed/lorsa-neurons-skip' },
  'neurons-recon-skip': { pile: 'kl-fixed/neurons-recon-skip', lorsa: 'kl-fixed/lorsa-neurons-recon-skip' },
  'linear-map': { pile: 'kl-eb/pile/linear', lorsa: 'kl-eb/pile/lorsa-linear', fw: 'kl-eb/fineweb/linear', fwLorsa: 'kl-eb/fineweb/lorsa-linear' },
  // Lorsa alone, real MLPs: shown in the Lorsa + MLP columns.
  lorsa: { lorsa: 'kl-eb/pile/lorsa', fwLorsa: 'kl-eb/fineweb/lorsa' },
};

// Graph scores of the full graph, BOS kept constant (the *_bos_zeroed means), over 315 prompts. A run
// dir has one summary.json, or shards s0..sN/summary.json that are merged here, weighted by their
// prompt counts. A run with fewer than all prompts is skipped.
const N_PROMPTS = 315;
function graph(rel) {
  const dir = join(RUNS, rel);
  const files = existsSync(join(dir, 'summary.json'))
    ? [join(dir, 'summary.json')]
    : existsSync(join(dir, 's0'))
      ? readdirSync(dir).filter((d) => /^s\d+$/.test(d)).map((d) => join(dir, d, 'summary.json'))
      : [];
  if (!files.length || !files.every((f) => existsSync(f))) return null;
  let n = 0;
  let rep = 0;
  let comp = 0;
  for (const f of files) {
    const buf = readFileSync(f);
    inputs[relative(RUNS, f)] = createHash('sha256').update(buf).digest('hex');
    const s = JSON.parse(buf.toString().replace(/\bNaN\b/g, 'null'));
    n += s.n_prompts;
    rep += s.replacement_score_bos_zeroed_mean * s.n_prompts;
    comp += s.completeness_score_bos_zeroed_mean * s.n_prompts;
  }
  if (n !== N_PROMPTS) return null;
  return { replacement: rep / n, completeness: comp / n };
}

// The CLT's MLP-only scores ran in two parts: the first 120 prompts on the CLT pod (pod2), the
// rest in three shards (fix). Merge their per-prompt rows, first by prompt id.
function graphRows(rels) {
  const rows = new Map();
  for (const rel of rels) {
    const path = join(RUNS, rel, 'scores.jsonl');
    const buf = readFileSync(path);
    inputs[relative(RUNS, path)] = createHash('sha256').update(buf).digest('hex');
    for (const line of buf.toString().split('\n').filter(Boolean)) {
      const r = JSON.parse(line.replace(/\bNaN\b/g, 'null'));
      if (!rows.has(r.id)) rows.set(r.id, r);
    }
  }
  if (rows.size !== N_PROMPTS) return null;
  const mean = (k) => [...rows.values()].reduce((a, r) => a + r[k], 0) / rows.size;
  return { replacement: mean('replacement_score_bos_zeroed'), completeness: mean('completeness_score_bos_zeroed') };
}

// Run dirs: mlp (MLP errors only), lorsa (Lorsa replaces attention), attn (attention as error).
// Neuron variants: runs/fixed (fixed-scale fits, neuron-fits-k64-fixed).
const GRAPH_RUNS = {
  plt: { mlp: 'bos/plt', lorsa: 'pod2/merged/lorsa-plt', attn: 'bos/plt-attnerr' },
  'skip-plt': { mlp: 'bos/skip', lorsa: 'lorsa4/s/lorsa-skiptc', attn: 'bos/skip-attnerr' },
  clt: { mlp: ['pod2/clt-score', 'fix/clt-score-0', 'fix/clt-score-1', 'fix/clt-score-2'], lorsa: 'fill/s/lorsa-clt', attn: 'fill/s/clt-attnerr' },
  neurons: { mlp: 'fixed/s/neurons', lorsa: 'fixed/s/lorsa-neurons', attn: 'fixed/s/neurons-attnerr' },
  'neurons-recon': { mlp: 'fixed/s/neurons-recon', lorsa: 'fixed/s/lorsa-neurons-recon', attn: 'fixed/s/neurons-recon-attnerr' },
  'neurons-skip': { mlp: 'fixed/s/neurons-skip', lorsa: 'fixed/s/lorsa-neurons-skip', attn: 'fixed/s/neurons-skip-attnerr' },
  'neurons-recon-skip': { mlp: 'fixed/s/neurons-recon-skip', lorsa: 'fixed/s/lorsa-neurons-recon-skip', attn: 'fixed/s/neurons-recon-skip-attnerr' },
};

function graphMetrics(variant) {
  const g = GRAPH_RUNS[variant] ?? {};
  const mlp = Array.isArray(g.mlp) ? graphRows(g.mlp) : g.mlp && graph(g.mlp);
  const lorsa = g.lorsa && graph(g.lorsa);
  const attn = g.attn && graph(g.attn);
  return {
    replacement_mlp: r3(mlp?.replacement),
    completeness_mlp: r3(mlp?.completeness),
    replacement_lorsa: r3(lorsa?.replacement),
    replacement_attn_err: r3(attn?.replacement),
  };
}

// DRAFT, typed from the project notes until they are read from their runs: FVU (fvu-lorsa,
// recon_ev) and depth deviation (depth).
const DRAFT = {
  plt: { fvu: 0.31, depth_deviation: 0 },
  clt: { depth_deviation: 0.82 },
  'skip-plt': { fvu: 0.21, depth_deviation: 0 },
  'linear-map': { fvu: 0.62 },
};

const VARIANTS = {
  plt: { name: 'PLT', params: { trainingTokens: 500e6 } },
  'skip-plt': { name: 'Skip PLT', params: { trainingTokens: 500e6 } },
  clt: { name: 'CLT', params: { trainingTokens: 150e6 } },
  neurons: { name: 'Neurons', params: {} },
  'neurons-recon': { name: 'Neurons + Recon', params: {} },
  'neurons-skip': { name: 'Neurons + Skip', params: {} },
  'neurons-recon-skip': { name: 'Neurons + Recon + Skip', params: {} },
  'linear-map': { name: 'Linear map', params: {} },
  lorsa: { name: 'Lorsa', params: { trainingTokens: 500e6 } },
};

const artifacts = Object.entries(VARIANTS).map(([variant, v]) => {
  const k = KL[variant];
  const pile = k.pile && summary(k.pile);
  const lorsa = k.lorsa && summary(k.lorsa);
  const fw = k.fw && summary(k.fw);
  const fwLorsa = k.fwLorsa && summary(k.fwLorsa);
  const metrics = {
    kl_mlp: r3(pile?.kl),
    top1_mlp: r3(pile?.top1),
    kl_lorsa_mlp: r3(lorsa?.kl),
    top1_lorsa_mlp: r3(lorsa?.top1),
    kl_fineweb_mlp: r3(fw?.kl),
    kl_fineweb_lorsa_mlp: r3(fwLorsa?.kl),
    ...graphMetrics(variant),
  };
  for (const key of Object.keys(metrics)) if (metrics[key] === undefined) delete metrics[key];
  for (const [key, value] of Object.entries(DRAFT[variant] ?? {})) metrics[key] ??= value;
  const width = variant === 'linear-map' || variant.startsWith('neurons') ? {} : { width: 16384 };
  return {
    key: `openaudit-2026-12/${variant}/${SUBJECT.toLowerCase()}`,
    method: 'attribution-graphs',
    variant,
    displayName: `${v.name}, Gemma 2 2B (OpenAudit)`,
    subject: SUBJECT,
    sites: [{ role: 'write', source: variant === 'lorsa' ? 'attention, layers 0-25' : 'MLP out, layers 0-25' }],
    params: {
      ...width,
      ...(variant === 'linear-map' ? {} : { topK: 64 }),
      ...(variant === 'neurons' ? {} : { trainingData: DATA }),
      ...v.params,
    },
    // The method's authors made the variant; OpenAudit trained or refit this artifact.
    credits: [{ name: 'OpenAudit' }],
    results: [{ eval: EVAL, version: VERSION, sourceUrl: CODE, metrics }],
  };
});

const sorted = Object.fromEntries(Object.entries(inputs).sort());
writeFileSync(OUT, `${JSON.stringify({ source: { runner: CODE, inputs: sorted }, artifacts }, null, 2)}\n`);
for (const a of artifacts) console.log(a.variant.padEnd(20), JSON.stringify(a.results[0].metrics));
