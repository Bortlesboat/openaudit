'use client';

import { bySuite, suiteHover, type SuiteInfo } from '@/components/catalog/eval-browser';
import { BestWorst, Leaders } from '@/components/catalog/leaders';
import { AboutLink, EvalLink } from '@/components/eval-link';
import Link from '@/components/link';
import { MENU_HEAD, MENU_LIST, MenuBlurHead, MenuPageLink, MoreLink } from '@/components/nav/nav-menu';
import type { Leader } from '@/lib/leaders';
import type { Compared } from '@/lib/method-compares';
import { mostFirsts } from '@/lib/method-feed';
import { suitePath } from '@/lib/methods';
import { cn } from '@/lib/utils';

/** An eval in a menu: its creator, date and summary (as in its `EvalHover`), its topic, and the 3
 * at each end. `top`: the first 3, which can overlap `worst`. `suite`: a podium column shows its
 * evals as a tree under it. `compares`: the method or job that it compares. `updated`: the time
 * (ISO) that it last had a version published. */
export type MenuEval = {
  label: string;
  slug: string;
  href: string;
  creator: string | null;
  date?: string | null;
  summary?: string | null;
  topic: string | null;
  worst: Leader[];
  best: Leader[];
  top?: Leader[];
  suite?: SuiteInfo;
  compares?: Compared | null;
  updated?: string | null;
};

/** The width of a menu's column of evals, in px. */
export const EVALS_WIDTH = 360;
/** The heads of a menu's columns, a little left of their rows. As tall as a `MenuPageLink`, so a
 * title lines up with one. */
export const COLUMN_HEAD = cn(MENU_HEAD, 'top-3 h-6 pr-4 pl-4');
/** The blur behind the heads. */
export const COLUMN_BLUR = 'h-11 bg-white/75';
/** A column's list. */
export const COLUMN_LIST = cn(MENU_LIST, 'pt-9 pb-1');
/** A line between rows that starts at the text, not at the left edge. */
export const COLUMN_RULE =
  '[li+&]:before:absolute [li+&]:before:top-0 [li+&]:before:right-0 [li+&]:before:left-5 [li+&]:before:h-px [li+&]:before:bg-slate-100';

/** A column of evals, each with its topic, worst and best. `href`: the page that the title opens.
 * `count`: all the evals, in the title. `more`: the evals that are not shown. `podium`: each eval
 * with what it compares, its creator and its best 3 with medals (no worst). */
export function MenuEvals({
  title,
  evals,
  count,
  more = 0,
  href,
  onPick,
  podium = false,
}: {
  title: string;
  evals: MenuEval[];
  count?: number;
  more?: number;
  href: string;
  onPick: () => void;
  podium?: boolean;
}) {
  return (
    <section aria-label={title} className="relative min-w-0">
      <MenuBlurHead className={COLUMN_HEAD} blur={COLUMN_BLUR}>
        <MenuPageLink href={href} onPick={onPick} count={count} className="pl-4">
          {title}
        </MenuPageLink>
      </MenuBlurHead>
      <ul className={COLUMN_LIST}>
        {evals.length === 0 && <li className="px-5 py-2 text-slate-500">No results yet.</li>}
        {podium && <ComparedEvals evals={evals} onPick={onPick} />}
        {!podium &&
          evals.map((e) => (
            <li
              key={e.href}
              className={cn('group relative flex flex-col gap-y-1.5 px-5 py-3.5 hover:bg-slate-50', COLUMN_RULE)}
            >
              {/* The row opens the eval. Only the name shows the eval's hover card. */}
              <Link href={e.href} onClick={onPick} aria-hidden tabIndex={-1} className="absolute inset-0" />
              <span className="flex min-w-0 items-baseline gap-x-1.5">
                <EvalLink
                  slug={e.slug}
                  href={e.href}
                  onClick={onPick}
                  className="relative z-10 max-w-full min-w-0 shrink-0 truncate text-sm leading-5 font-semibold text-slate-800 group-hover:text-sky-700 group-hover:underline"
                >
                  {e.label}
                </EvalLink>
                {e.topic && <span className="truncate text-[11px] text-slate-500">{e.topic}</span>}
              </span>
              {e.worst.length + e.best.length > 0 && (
                <BestWorst
                  best={e.best}
                  worst={e.worst}
                  onPick={onPick}
                  ranked={false}
                  compact
                  warnBest
                  className="pl-4"
                />
              )}
            </li>
          ))}
        <li className="px-3 pt-1">
          <MoreLink href={href} count={more} onPick={onPick} />
        </li>
      </ul>
    </section>
  );
}

/** The rows of a podium column (`li`s), in the order of `evals`, as on the Methods page. Each eval and
 * suite shows the method (or topic) that it compares above its name. A suite is one row, without its
 * evals: its page lists them. */
function ComparedEvals({ evals, onPick }: { evals: MenuEval[]; onPick?: () => void }) {
  return bySuite(evals).map((item) =>
    'row' in item ? (
      <PodiumEval key={item.row.href} eval={item.row} onPick={onPick} compares={item.row.compares ?? null} />
    ) : (
      <SuiteEvals
        key={item.suite.slug}
        suite={item.suite}
        evals={item.rows}
        onPick={onPick}
        compares={item.rows[0].compares ?? null}
      />
    ),
  );
}

/** The home page's groups: `evals` by what they compare, in the order of `evals` (as in the Safety
 * Methods menu): each group where its first eval is, and its evals in their order. Evals that
 * compare nothing go last. */
export function byCompared(evals: MenuEval[]) {
  const groups = new Map<string, { compares: Compared | null; evals: MenuEval[] }>();
  for (const e of evals) {
    const key = e.compares?.key ?? '';
    const group = groups.get(key) ?? { compares: e.compares ?? null, evals: [] };
    groups.set(key, { ...group, evals: [...group.evals, e] });
  }
  return [...groups.values()].sort((a, b) => Number(!a.compares) - Number(!b.compares));
}

/** The method (a link) or topic that a row compares, above the row's name. */
function ComparedEyebrow({ compares: c, onPick }: { compares: Compared | null; onPick?: () => void }) {
  if (!c) return null;
  const text = 'w-fit max-w-full truncate text-[9px] leading-3 font-semibold tracking-wide text-slate-400 uppercase';
  return c.href ? (
    <Link href={c.href} onClick={onPick} className={cn(text, 'relative z-10 hover:text-sky-800 hover:underline')}>
      {c.label}
    </Link>
  ) : (
    <span className={text}>{c.label}</span>
  );
}

const NAME =
  'relative z-10 min-w-0 truncate text-[13px] leading-5 font-semibold text-slate-800 group-hover:text-sky-800 group-hover:underline';
const MEDALS = 'gap-y-1.5 pl-2 [&_a]:font-medium [&_a]:text-slate-600';

/** A suite: a row that opens it, with what it compares above its name, its count of evals after
 * it, its creator at the right, and the 3 with the most first places on its evals. Only the name
 * shows the suite's hover card. */
function SuiteEvals({
  suite,
  evals,
  onPick,
  compares,
}: {
  suite: SuiteInfo;
  evals: MenuEval[];
  onPick?: () => void;
  compares: Compared | null;
}) {
  const href = suitePath(suite.slug);
  const top = mostFirsts(evals).map((r) => ({ ...r, score: '', bar: null }));
  return (
    <li className={cn('relative', COLUMN_RULE)}>
      <div className="group relative flex flex-col gap-y-2 py-3.5 pr-6 pl-6 transition-colors hover:bg-sky-50">
        <Link href={href} onClick={onPick} aria-hidden tabIndex={-1} className="absolute inset-0" />
        <span className="flex min-w-0 flex-col">
          <ComparedEyebrow compares={compares} onPick={onPick} />
          <span className="flex min-w-0 items-baseline gap-x-2">
            <AboutLink href={href} info={suiteHover(suite)} onClick={onPick} className={NAME}>
              {suite.label}
            </AboutLink>
            <span className="shrink-0 text-[10px] leading-5 font-bold tracking-wide text-slate-400 uppercase">
              {evals.length} {evals.length === 1 ? 'Eval' : 'Evals'}
            </span>
            {suite.creator && (
              <span className="ml-1 min-w-0 flex-1 truncate text-right text-[11px] text-slate-400">
                {suite.creator}
              </span>
            )}
          </span>
        </span>
        {top.length > 0 && <Leaders leaders={top} medals onPick={onPick} className={MEDALS} />}
      </div>
    </li>
  );
}

/** An eval as on the Methods page, with no summary, date or topic, in a row that opens it: what it
 * compares, its name, its creator at the far right (it truncates), and its best 3. Only the name
 * shows the eval's hover card. */
function PodiumEval({
  eval: e,
  onPick,
  compares = null,
}: {
  eval: MenuEval;
  onPick?: () => void;
  compares?: Compared | null;
}) {
  const top = e.top ?? e.best;
  return (
    <li
      className={cn(
        'group/variant group relative flex flex-col gap-y-2 py-3.5 pr-6 pl-6 transition-colors hover:bg-sky-50',
        COLUMN_RULE,
      )}
    >
      <Link href={e.href} onClick={onPick} aria-hidden tabIndex={-1} className="absolute inset-0" />
      <span className="flex min-w-0 flex-col">
        <ComparedEyebrow compares={compares} onPick={onPick} />
        <span className="flex min-w-0 items-baseline gap-x-2">
          <EvalLink slug={e.slug} href={e.href} onClick={onPick} className={NAME}>
            {e.label}
          </EvalLink>
          {e.creator && (
            <span className="ml-1 min-w-0 flex-1 truncate text-right text-[11px] text-slate-400">{e.creator}</span>
          )}
        </span>
      </span>
      {top.length > 0 && (
        <Leaders
          leaders={top}
          medals
          scores={false}
          barClassName="h-2"
          onPick={onPick}
          nameClassName="text-xs"
          className={MEDALS}
        />
      )}
    </li>
  );
}
