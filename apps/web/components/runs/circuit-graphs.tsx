'use client';

import { Section } from '@/components/catalog/parts';
import { SegmentedControl } from '@/components/ui/segmented-control';
import type { CircuitGraphs, GraphScores } from '@/lib/runs/circuit-graphs';
import { useState } from 'react';

const num = (v?: number) => (v == null ? '—' : v.toFixed(3));

/** The error share of each layer, MLP over attention, as a small stacked bar chart. `max`: the
 * share at the top of the chart, the same for all rows of a setting. */
function ErrorBars({ e, max, layers }: { e: NonNullable<GraphScores['errorByLayer']>; max: number; layers: number }) {
  const h = 28;
  const w = 4;
  const gap = 1;
  const y = (v: number) => (max ? (v / max) * h : 0);
  return (
    <svg
      width={layers * (w + gap)}
      height={h}
      role="img"
      aria-label="Error share by layer"
      className="block overflow-visible"
    >
      {Array.from({ length: layers }, (_, i) => {
        const m = y(e.mlp[i]!);
        const a = y(e.attn[i]!);
        return (
          <g key={i}>
            <title>{`Layer ${i}: MLP error ${e.mlp[i]!.toFixed(3)}, attention error ${e.attn[i]!.toFixed(3)}`}</title>
            <rect x={i * (w + gap)} y={0} width={w} height={h} className="fill-transparent" />
            <rect x={i * (w + gap)} y={h - m} width={w} height={m} className="fill-sky-600" />
            <rect x={i * (w + gap)} y={h - m - a} width={w} height={a} className="fill-slate-400" />
          </g>
        );
      })}
    </svg>
  );
}

/**
 * Each replacement's attribution graph of the sample: its replacement score in each setting, its
 * completeness with MLP errors only, and, for the picked setting, the share of the graph's input
 * that each layer's error nodes carry.
 */
export function CircuitGraphsView({ graphs, names }: { graphs: CircuitGraphs; names: Record<string, string> }) {
  const settings = Object.keys(graphs.settings);
  const keys = [...new Set([...Object.keys(names), ...Object.keys(graphs.variants)])].filter((k) => graphs.variants[k]);
  const charted = settings.filter((s) => keys.some((k) => graphs.variants[k]![s]?.errorByLayer));
  const [setting, setSetting] = useState(charted[0] ?? settings[0]!);
  const max = Math.max(
    0,
    ...keys.flatMap((k) => {
      const e = graphs.variants[k]![setting]?.errorByLayer;
      return e ? e.mlp.map((m, i) => m + e.attn[i]!) : [];
    }),
  );
  return (
    <Section
      title="Attribution Graphs"
      info={
        <>
          One full, unpruned attribution graph of this prompt for each replacement. The replacement score is the share
          of the graph&apos;s input that does not come from error nodes; the completeness score counts only the direct
          inputs. Both keep BOS constant. The chart shows the error share of each layer (MLP and attention) in the
          picked setting.
        </>
      }
    >
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="text-slate-500">
            <tr>
              <th className="py-1.5 pr-3 text-left font-medium">Replacement</th>
              {settings.map((s) => (
                <th key={s} className="w-24 min-w-24 px-1.5 py-1.5 text-right align-bottom leading-tight font-medium">
                  {graphs.settings[s]}
                </th>
              ))}
              <th className="w-24 min-w-24 px-1.5 py-1.5 text-right align-bottom leading-tight font-medium">
                Completeness ({graphs.settings[settings[0]!]})
              </th>
              {charted.length > 0 && (
                <th className="py-1.5 pl-4 text-left align-bottom font-medium">
                  {charted.length > 1 ? (
                    <SegmentedControl
                      label="Setting"
                      small
                      light
                      className="h-6"
                      value={setting}
                      options={charted.map((s) => ({ value: s, label: graphs.settings[s]! }))}
                      onValueChange={setSetting}
                    />
                  ) : (
                    'Error Share by Layer'
                  )}
                </th>
              )}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {keys.map((k) => {
              const g = graphs.variants[k]!;
              const e = g[setting]?.errorByLayer;
              return (
                <tr key={k} className="border-t border-slate-100">
                  <td className="py-2 pr-3 font-medium whitespace-nowrap text-slate-800">{names[k] ?? k}</td>
                  {settings.map((s) => (
                    <td
                      key={s}
                      className={g[s] ? 'px-1.5 text-right text-slate-700' : 'px-1.5 text-right text-slate-400'}
                    >
                      {num(g[s]?.replacement)}
                    </td>
                  ))}
                  <td className="px-1.5 text-right text-slate-700">{num(g[settings[0]!]?.completeness)}</td>
                  {charted.length > 0 && (
                    <td className="py-1 pl-4">
                      {e ? (
                        <ErrorBars e={e} max={max} layers={graphs.layers} />
                      ) : (
                        <span className="text-slate-400">—</span>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {charted.length > 0 && (
        <p className="flex items-center gap-x-3 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-x-1">
            <span aria-hidden className="size-2 rounded-sm bg-sky-600" /> MLP error
          </span>
          <span className="inline-flex items-center gap-x-1">
            <span aria-hidden className="size-2 rounded-sm bg-slate-400" /> Attention error
          </span>
          <span>Layers 0 to {graphs.layers - 1}, left to right</span>
        </p>
      )}
    </Section>
  );
}
