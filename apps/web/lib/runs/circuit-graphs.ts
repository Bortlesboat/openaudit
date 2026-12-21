import type { Transcript } from '@openaudit/spec';

/** One replacement's attribution graph of a sample in one setting: its replacement and
 * completeness scores (BOS kept constant), and the share of the graph's input that each layer's MLP
 * and attention error nodes carry. */
export type GraphScores = {
  replacement: number;
  completeness: number;
  errorByLayer?: { mlp: number[]; attn: number[] };
};

/** The attribution graphs of one sample (`replacement-model-fidelity-logs.py`). `settings`: the name
 * of each setting (MLP errors only, Lorsa replaces attention, attention as error). `variants`: by
 * score key, then setting. */
export type CircuitGraphs = {
  layers: number;
  settings: Record<string, string>;
  variants: Record<string, Record<string, GraphScores>>;
};

/** The metadata keys that the graph view shows, so the other metadata leaves them out. */
export const GRAPH_KEYS = ['circuitGraphs'];

const isNumbers = (v: unknown, n: number): v is number[] =>
  Array.isArray(v) && v.length === n && v.every((x) => typeof x === 'number');

function isGraph(v: unknown, n: number): v is GraphScores {
  const g = v as Partial<GraphScores> | null;
  if (!g || typeof g.replacement !== 'number' || typeof g.completeness !== 'number') return false;
  const e = g.errorByLayer;
  return e === undefined || (isNumbers(e.mlp, n) && isNumbers(e.attn, n));
}

/** The transcript's graphs, or null when it has none or its shape is wrong. A graph of a wrong
 * shape is left out. */
export function circuitGraphsOf(transcript?: Transcript | null): CircuitGraphs | null {
  const { inspect } = (transcript?.extensions ?? {}) as { inspect?: { metadata?: Record<string, unknown> } };
  const g = inspect?.metadata?.circuitGraphs as Partial<CircuitGraphs> | undefined;
  if (!g || typeof g.layers !== 'number' || !g.settings || typeof g.settings !== 'object') return null;
  const n = g.layers;
  const variants = Object.entries(g.variants ?? {}).flatMap(([key, bySetting]) => {
    const ok = Object.entries(bySetting ?? {}).filter(([, v]) => isGraph(v, n));
    return ok.length ? [[key, Object.fromEntries(ok)] as const] : [];
  });
  if (!variants.length) return null;
  return { layers: n, settings: g.settings, variants: Object.fromEntries(variants) };
}
