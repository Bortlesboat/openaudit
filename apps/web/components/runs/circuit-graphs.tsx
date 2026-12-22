'use client';

import { Section } from '@/components/catalog/parts';
import { SortTable, type SortColumn, type SortRow } from '@/components/runs/sortable-table';
import { SegmentedControl } from '@/components/ui/segmented-control';
import { byFirstSetting, type CircuitGraphs, type GraphScores } from '@/lib/runs/circuit-graphs';
import { ExternalLink } from 'lucide-react';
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

const STICKY = 'sticky left-0 z-10';
const NUM = 'w-24 min-w-24 px-1.5 text-right';

/**
 * Each replacement's attribution graph of the sample: its replacement score in each setting, its
 * completeness with MLP errors only, the link to its pruned graph on Neuronpedia, and, for the
 * picked setting, the share of the graph's input that each layer's error nodes carry. Rows start
 * with the best replacement score with MLP errors only; the score headers sort. With one setting
 * (MLP errors only), the headers do not name it and there is no setting picker.
 */
export function CircuitGraphsView({ graphs, names }: { graphs: CircuitGraphs; names: Record<string, string> }) {
  const settings = Object.keys(graphs.settings);
  const first = settings[0]!;
  // One setting: its name goes in the section's info, not in each header.
  const of = (label: string) => (settings.length > 1 ? `${label} (${graphs.settings[first]})` : label);
  const keys = byFirstSetting(
    graphs,
    [...new Set([...Object.keys(names), ...Object.keys(graphs.variants)])].filter((k) => graphs.variants[k]),
  );
  const charted = settings.filter((s) => keys.some((k) => graphs.variants[k]![s]?.errorByLayer));
  // The pruned graphs on Neuronpedia: MLP errors only (the first setting).
  const linked = keys.some((k) => graphs.variants[k]![first]?.graphUrl);
  const [setting, setSetting] = useState(charted[0] ?? first);
  const attention = keys.some((k) => graphs.variants[k]![setting]?.errorByLayer?.attn.some((v) => v > 0));
  const max = Math.max(
    0,
    ...keys.flatMap((k) => {
      const e = graphs.variants[k]![setting]?.errorByLayer;
      return e ? e.mlp.map((m, i) => m + e.attn[i]!) : [];
    }),
  );
  const columns: SortColumn[] = [
    { key: 'name', label: 'Replacement', className: `${STICKY} bg-white pl-0 pr-3 text-left whitespace-nowrap` },
    ...settings.map((s) => ({
      key: `r:${s}`,
      label: settings.length > 1 ? graphs.settings[s] : 'Replacement Score',
      className: `${NUM} align-bottom leading-tight [&>span]:justify-end [&_button]:text-right`,
    })),
    {
      key: 'completeness',
      label: of('Completeness'),
      className: `${NUM} align-bottom leading-tight [&>span]:justify-end [&_button]:text-right`,
    },
    ...(linked
      ? [
          {
            key: 'graph',
            label: of('Graph'),
            sorts: false as const,
            className: 'px-1.5 align-bottom leading-tight whitespace-nowrap',
          },
        ]
      : []),
    ...(charted.length > 0
      ? [
          {
            key: 'chart',
            sorts: false as const,
            className: 'pl-4 align-bottom',
            label:
              charted.length > 1 ? (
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
              ),
          },
        ]
      : []),
  ];
  const rows: SortRow[] = keys.map((k) => {
    const g = graphs.variants[k]!;
    const e = g[setting]?.errorByLayer;
    const url = g[first]?.graphUrl;
    return {
      key: k,
      values: {
        name: names[k] ?? k,
        ...Object.fromEntries(settings.map((s) => [`r:${s}`, g[s]?.replacement ?? null])),
        completeness: g[first]?.completeness ?? null,
      },
      node: (
        <tr key={k}>
          <td className={`${STICKY} bg-white py-2 pr-3 font-medium whitespace-nowrap text-slate-800`}>
            {names[k] ?? k}
          </td>
          {settings.map((s) => (
            <td key={s} className={`${NUM} ${g[s] ? 'text-slate-700' : 'text-slate-400'}`}>
              {num(g[s]?.replacement)}
            </td>
          ))}
          <td className={`${NUM} text-slate-700`}>{num(g[first]?.completeness)}</td>
          {linked && (
            <td className="px-1.5">
              {url ? (
                <a
                  href={url}
                  target="_blank"
                  rel="noreferrer"
                  title={`Open the ${names[k] ?? k} graph of this prompt on Neuronpedia`}
                  className="inline-flex items-center gap-x-1 font-medium whitespace-nowrap text-sky-700 hover:underline"
                >
                  Open Graph <ExternalLink aria-hidden className="size-3 text-slate-400" />
                </a>
              ) : (
                <span className="text-slate-400">—</span>
              )}
            </td>
          )}
          {charted.length > 0 && (
            <td className="py-1 pl-4">
              {e ? <ErrorBars e={e} max={max} layers={graphs.layers} /> : <span className="text-slate-400">—</span>}
            </td>
          )}
        </tr>
      ),
    };
  });
  return (
    <Section
      title="Attribution Graphs"
      info={
        <>
          One full, unpruned attribution graph of this prompt for each replacement. The replacement score is the share
          of the graph&apos;s input that does not come from error nodes; the completeness score counts only the direct
          inputs. Both keep BOS constant.{' '}
          {settings.length > 1
            ? 'The chart shows the error share of each layer (MLP and attention) in the picked setting.'
            : "The graphs have MLP error nodes only: attention is the model's own. The chart shows the error share of each layer."}{' '}
          Open Graph shows the graph with MLP errors only on Neuronpedia, pruned to the nodes and edges that carry 80%
          of the influence.
        </>
      }
    >
      <div className="overflow-x-auto">
        <SortTable
          columns={columns}
          rows={rows}
          className="text-xs tabular-nums"
          headClassName="static bg-white [&_th]:py-1.5"
        />
      </div>
      {charted.length > 0 && (
        <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-x-1">
            <span aria-hidden className="size-2 rounded-sm bg-sky-600" /> MLP error
          </span>
          {attention && (
            <span className="inline-flex items-center gap-x-1">
              <span aria-hidden className="size-2 rounded-sm bg-slate-400" /> Attention error
            </span>
          )}
          <span>Layers 0 to {graphs.layers - 1}, left to right</span>
        </p>
      )}
      <p className="text-[11px] text-slate-500">
        Substitution KL is not shown per prompt: it is measured on 32 held-out Pile windows of 1,024 tokens, not on
        these prompts, and is in the eval&apos;s results.
      </p>
    </Section>
  );
}
