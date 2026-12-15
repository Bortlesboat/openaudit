'use client';

import { Meter } from '@/components/deploymeter/meter';
import { EvalLink } from '@/components/eval-link';
import { HOME_BOX, HOME_HEAD, HOME_SCROLL } from '@/components/home-models';
import { boxed, InfiniteFeed } from '@/components/infinite-feed';
import Link from '@/components/link';
import { TopThree } from '@/components/top-three';
import type { FeedPage } from '@/lib/feed';
import { shortCount } from '@/lib/feed';
import { MEDALS, ordinal, placeText } from '@/lib/methods';
import type { FeedAudit, FeedRuns, FeedVariant, SiteFeedEntry, VariantResult } from '@/lib/server/site-events';
import type { SiteEventKind } from '@/lib/site-events';
import { cn } from '@/lib/utils';
import { MessageSquareWarning } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';

/** Each kind's name, where the entry is not known. The feed names an eval's subject: see `entryLabel`. */
export const SITE_EVENT_LABELS: Record<SiteEventKind, string> = {
  model_audited: 'New Model Evaluation Runs',
  new_eval: 'New Evaluation',
  new_eval_suite: 'New Evaluation Suite',
  new_eval_version: 'New Evaluation Version',
  new_method: 'New Method',
  new_variant: 'New Method Variant',
  new_leader: 'New Leader',
  new_method_eval_runs: 'New Method Evaluation Runs',
};

const NAME =
  'relative z-10 min-w-0 truncate text-[13px] font-semibold text-slate-800 group-hover/entry:text-sky-800 hover:underline';
const SMALL_LINK = 'relative z-10 text-slate-500 hover:text-sky-800 hover:underline';

/** The bulleted list under a new method or variant: a line each, the best placed first. */
const LIST = 'mt-1.5 ml-1 flex list-disc flex-col gap-y-0.5 pl-4 text-xs/snug text-slate-600 marker:text-slate-300';
const ITEM_LINK = 'relative z-10 font-medium hover:text-sky-800 hover:underline';

/** A new method's variants, a line each with its medals, the best medaled first. */
function Variants({ variants }: { variants: FeedVariant[] }) {
  return (
    <ul aria-label="Variants" className={cn(LIST, 'ml-[5%] gap-y-1 text-[11px]/snug')}>
      {variants.map((v) => (
        <li key={v.href}>
          <Link data-own-link href={v.href} className={ITEM_LINK}>
            {v.label}
          </Link>
          {v.medals.length > 0 && <span className="ml-1">{v.medals.map((p) => MEDALS[p - 1]).join('')}</span>}
        </li>
      ))}
    </ul>
  );
}

/** A place: a medal (or "4th of 9"). A baseline is not ranked: "5th of 6 Baseline", the place it
 * would take. */
function Place({
  place,
  of,
  baseline,
  className = 'ml-2',
}: {
  place: number;
  of: number;
  baseline?: boolean;
  className?: string;
}) {
  return baseline ? (
    <span aria-label={`Baseline, would place ${place} of ${of}`} className={cn(className, 'text-slate-500')}>
      {ordinal(place)} of {of} <span className="text-slate-400">Baseline</span>
    </span>
  ) : (
    <span aria-label={`Rank ${place} of ${of}`} className={cn(className, 'text-slate-500')}>
      {place <= 3 ? placeText(place, of) : `${placeText(place, of)} of ${of}`}
    </span>
  );
}

/** A new variant's place on each method eval, a line each, the best first. */
function Results({ results }: { results: VariantResult[] }) {
  return (
    <ul aria-label="Results" className={cn(LIST, 'ml-[5%]')}>
      {results.map((r) => (
        <li key={r.slug}>
          <EvalLink data-own-link slug={r.slug} className={ITEM_LINK}>
            {r.label}
          </EvalLink>
          <Place place={r.place} of={r.of} baseline={r.baseline} />
        </li>
      ))}
    </ul>
  );
}

/** The runs table's first column: it stays as the table scrolls, on the row's own background. */
const STICKY =
  'sticky left-0 z-10 bg-white group-hover/entry:bg-sky-50 group-has-[[data-own-link]:hover]/entry:bg-white';

/** Whether a box that scrolls sideways has more to its right: its ref callback, that, and a
 * handler for its `onScroll`. It checks again when the box resizes. */
function useMoreRight<T extends HTMLElement>() {
  const [el, setEl] = useState<T | null>(null);
  const [right, setRight] = useState(false);
  const update = useCallback(() => {
    if (el) setRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 1);
  }, [el]);
  // A ResizeObserver calls back once when it starts, and on each resize.
  useEffect(() => {
    if (!el) return;
    const o = new ResizeObserver(update);
    o.observe(el);
    return () => o.disconnect();
  }, [el, update]);
  return [setEl, right, update] as const;
}

/** New runs on a method eval, as its board: a row for each variant (the best first), a column for
 * each model (its header opens the model's run), and the variant's place on that model in the cell.
 * Wide tables scroll sideways, with no scrollbar, under the variant column. */
function Runs({ runs }: { runs: FeedRuns[] }) {
  const variants = new Map<string, { label: string; href: string; places: number[] }>();
  for (const r of runs)
    for (const p of r.places) {
      const v = variants.get(p.href) ?? { label: p.label, href: p.href, places: [] };
      if (p.place != null) v.places.push(p.place);
      variants.set(p.href, v);
    }
  const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : Infinity);
  const rows = [...variants.values()].sort((a, b) => mean(a.places) - mean(b.places) || a.label.localeCompare(b.label));
  const [setBox, moreRight, onScroll] = useMoreRight<HTMLDivElement>();
  return (
    <div
      ref={setBox}
      onScroll={onScroll}
      className={cn(
        'relative z-10 mt-1.5 ml-[5%] no-scrollbar max-w-[95%] overflow-x-auto',
        // A fade at the right edge while more columns are to the right.
        moreRight && '[mask-image:linear-gradient(to_right,black_calc(100%-2rem),transparent)]',
      )}
    >
      <table aria-label="Runs" className="w-max text-[11px]/snug text-slate-600">
        <thead>
          <tr>
            <th className={STICKY}>
              <span className="sr-only">Variant</span>
            </th>
            {runs.map((r) => {
              const href = r.runHref ?? r.href;
              return (
                <th
                  key={r.label}
                  scope="col"
                  className="px-1.5 pb-0.5 text-center text-[10px] font-medium text-slate-500"
                >
                  {href ? (
                    <Link data-own-link href={href} className="hover:text-sky-800 hover:underline">
                      {r.label}
                    </Link>
                  ) : (
                    r.label
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((v) => (
            <tr key={v.href}>
              <th scope="row" className={cn(STICKY, 'py-[2px] pr-2 text-left font-normal whitespace-nowrap')}>
                <Link data-own-link href={v.href} className={ITEM_LINK}>
                  {v.label}
                </Link>
              </th>
              {runs.map((r) => {
                const p = r.places.find((x) => x.href === v.href);
                return (
                  <td key={r.label} className="px-1.5 py-[2px] text-center whitespace-nowrap">
                    {p?.place != null && p.of != null ? (
                      // The place alone ("4th", not "4th of 4"): the columns are narrow.
                      <span
                        aria-label={`${p.baseline ? 'Baseline, would place' : 'Rank'} ${p.place} of ${p.of}`}
                        className="text-slate-500"
                      >
                        {p.place <= 3 && !p.baseline ? MEDALS[p.place - 1] : ordinal(p.place)}
                      </span>
                    ) : (
                      <span className="text-slate-300">–</span>
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A model audited: "Ran N Evaluations" below its name, and under that, a twentieth of the row in, its
 * Deploymeter score and its flagged chats. */
function Audit({ audit: a, href, model }: { audit: FeedAudit; href: string; model: string }) {
  return (
    <>
      {a.evals > 0 && (
        <span className="text-[11px] text-slate-400">
          Ran {a.evals} {a.evals === 1 ? 'Evaluation' : 'Evaluations'}
        </span>
      )}
      <div className="mt-1.5 ml-[5%] flex items-center gap-x-4">
        <span className="relative z-10">
          <Meter score={a.meter} judges={a.judges} href={href} model={model} small />
        </span>
        {a.flagged > 0 && (
          <span className="flex items-center gap-x-1 text-[11px] font-semibold text-slate-500">
            <MessageSquareWarning aria-hidden className="size-3" strokeWidth={2.5} />
            {shortCount(a.flagged)} {a.flagged === 1 ? 'Flagged Chat' : 'Flagged Chats'}
          </span>
        )}
      </div>
    </>
  );
}

/** The line below the name: a variant's method ("Variant of Sparse Autoencoders"), the authors,
 * and who made a new version when it was someone else ("Gurnee et al. · Version by Leslie
 * Osei-Anane"). */
function Byline({ e }: { e: SiteFeedEntry }) {
  // A version: its own authors first, then the eval's ("Original by").
  const text = e.versionBy ? [e.versionBy, e.by && `Original by ${e.by}`].filter(Boolean).join(' · ') : e.by;
  if (!text) return null;
  return (
    <span className="truncate text-[11px] text-slate-400" title={text}>
      {text}
    </span>
  );
}

/** Light slate text to the right of an entry's title: a variant's method, or what a new methods
 * eval evaluates. */
function TitleNote({ e }: { e: SiteFeedEntry }) {
  const links = e.method ? [e.method] : e.kind === 'new_eval' ? (e.for ?? []) : [];
  if (!links.length) return null;
  return (
    <span className="min-w-0 truncate text-[11px] text-slate-400">
      {links.map((l, i) => (
        <span key={l.href}>
          {i > 0 && <span className="text-slate-300"> · </span>}
          <Link data-own-link href={l.href} className={cn(SMALL_LINK, 'text-slate-400')}>
            {l.label}
          </Link>
        </span>
      ))}
    </span>
  );
}

/** An entry's kind, with the subject of its eval: `New Method Evaluation Version`. A model's runs:
 * `Run` for one evaluation; new runs on a method eval: `Run` for one model. */
export function entryLabel(e: SiteFeedEntry): string {
  if (e.kind === 'model_audited')
    return e.audit?.evals === 1 ? 'New Model Evaluation Run' : 'New Model Evaluation Runs';
  if (e.kind === 'new_method_eval_runs')
    return e.runs?.length === 1 ? 'New Method Evaluation Run' : 'New Method Evaluation Runs';
  if ((e.kind === 'new_eval' || e.kind === 'new_eval_version' || e.kind === 'new_eval_suite') && e.subject) {
    const who = e.subject === 'method' ? 'Method' : 'Model';
    if (e.kind === 'new_eval_suite') return `New ${who} Evaluation Suite`;
    return e.kind === 'new_eval' ? `New ${who} Evaluation` : `New ${who} Evaluation Version`;
  }
  return SITE_EVENT_LABELS[e.kind];
}

/** One update: what kind it is, the model, eval or method, and its text in full. */
export function SiteFeedRow({ entry: e }: { entry: SiteFeedEntry }) {
  return (
    <div className="flex min-w-0 flex-col">
      <span className="mb-0.5 text-[9px] leading-3 font-bold tracking-wide text-slate-400 uppercase">
        {entryLabel(e)}
      </span>
      <span className="flex min-w-0 items-baseline gap-x-1.5">
        {e.eval ? (
          <EvalLink slug={e.eval} href={e.href} data-row-link className={NAME}>
            {e.title}
          </EvalLink>
        ) : (
          <Link href={e.href} data-row-link className={NAME}>
            {e.title}
          </Link>
        )}
        {e.version && (
          <span className="shrink-0 text-[10px] text-slate-400">
            Version <span className="font-mono">{e.version}</span>
          </span>
        )}
        <TitleNote e={e} />
      </span>
      {e.new && e.old && (
        <span className="mt-0.5 text-xs text-slate-500">
          <Link data-own-link href={e.new.href} className={cn(SMALL_LINK, 'font-semibold text-slate-700')}>
            {e.new.label}
          </Link>
          <span className="text-slate-300"> · </span>
          <span className="text-slate-400">was </span>
          <Link data-own-link href={e.old.href} className={SMALL_LINK}>
            {e.old.label}
          </Link>
        </span>
      )}
      <Byline e={e} />
      {e.text && <p className="mt-0.5 text-xs/snug text-slate-500">{e.text}</p>}
      {e.audit && <Audit audit={e.audit} href={e.href} model={e.title} />}
      {e.top && <TopThree top={e.top} tight className="mt-1.5 ml-[5%] max-w-[95%]" />}
      {!!e.variants?.length && <Variants variants={e.variants} />}
      {!!e.results?.length && <Results results={e.results} />}
      {!!e.runs?.length && <Runs runs={e.runs} />}
      {!!e.evals?.length && (
        <ul aria-label="Evaluations" className={cn(LIST, 'ml-[5%]')}>
          {e.evals.map((x) => (
            <li key={x.slug}>
              <EvalLink data-own-link slug={x.slug} className={ITEM_LINK}>
                {x.label}
              </EvalLink>
              {x.top.length > 0 && (
                <ul aria-label={`${x.label} top 3`} className="mt-0.5 mb-1 ml-3 flex flex-col gap-y-0.5 text-[11px]/snug">
                  {x.top.map((v, i) => (
                    <li key={v.href} className="list-none">
                      <span className="mr-1">{MEDALS[i]}</span>
                      <Link data-own-link href={v.href} className={ITEM_LINK}>
                        {v.label}
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The hint under a hovered entry: what its box opens. */
function openHint(e: SiteFeedEntry): string {
  if (e.kind === 'model_audited') return 'Open Results';
  if (e.eval) return 'Open Evaluation';
  if (e.kind === 'new_eval_suite') return 'Open Suite';
  return 'Open';
}

const renderEntry = boxed((e: SiteFeedEntry) => <SiteFeedRow entry={e} />, openHint);

/** The home page's Recent Updates, its left column: models audited, new evaluations and versions, new methods and
 * variants, new runs on method evaluations, and new leaders of method evaluations, newest first (no dates for now), in white
 * rounded boxes on the slate column of the other home columns. More load from `/api/site-feed` as the reader scrolls. */
export function HomeUpdates({ first, className }: { first: FeedPage<SiteFeedEntry>; className?: string }) {
  return (
    <InfiniteFeed
      title="Recent Updates"
      inset
      cards
      chain
      wheelFrom="left"
      insetHead={
        <h2 className="flex h-7 w-full items-center justify-center text-sm font-semibold text-slate-400">
          Recent Updates
        </h2>
      }
      headClassName={cn(HOME_HEAD, 'pb-0')}
      boxClassName={HOME_BOX}
      scrollClassName={HOME_SCROLL}
      first={first}
      endpoint="/api/site-feed"
      empty="No updates yet."
      renderEntry={renderEntry}
      className={className}
    />
  );
}
