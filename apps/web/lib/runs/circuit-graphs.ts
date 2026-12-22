import type { Transcript } from '@openaudit/spec';

/** One replacement's attribution graph of a sample in one setting: its replacement and
 * completeness scores (BOS kept constant), the share of the graph's input that each layer's MLP
 * and attention error nodes carry, and the link to the pruned graph on Neuronpedia, where there is
 * one (MLP errors only). */
export type GraphScores = {
  replacement: number;
  completeness: number;
  errorByLayer?: { mlp: number[]; attn: number[] };
  graphUrl?: string;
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
  if (g.graphUrl !== undefined && !(typeof g.graphUrl === 'string' && g.graphUrl.startsWith('https://'))) return false;
  return e === undefined || (isNumbers(e.mlp, n) && isNumbers(e.attn, n));
}

/** `keys` by the replacement score of the first setting (MLP errors only), highest first; a key
 * with no score there goes last, in its order. */
export function byFirstSetting(graphs: CircuitGraphs, keys: string[]): string[] {
  const first = Object.keys(graphs.settings)[0];
  const score = (k: string) => (first ? graphs.variants[k]?.[first]?.replacement : undefined);
  return keys
    .map((k, i) => ({ k, i, v: score(k) }))
    .sort((a, b) =>
      a.v == null || b.v == null ? (a.v == null ? 1 : 0) - (b.v == null ? 1 : 0) || a.i - b.i : b.v - a.v || a.i - b.i,
    )
    .map((x) => x.k);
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
