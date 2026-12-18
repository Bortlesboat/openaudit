import type { Prisma, PrismaClient } from '#prisma';
import type { SiteFeedEntry } from '@/lib/server/site-events';

// The home page's Latest Updates (`site_event`). The writers (card publish, the seed import, the
// backfill) build events here and add them with `recordSiteEvents`, which skips an event whose
// `key` is there already, so each writer can run again. Refs are natural keys, not ids, so an
// event copies to production as it is.

export const SITE_EVENT_KINDS = [
  'model_audited',
  'new_eval',
  'new_eval_suite',
  'new_eval_version',
  'new_method',
  'new_variant',
  'new_leader',
  'new_method_eval_runs',
  'eval_data_fix',
] as const;
export type SiteEventKind = (typeof SITE_EVENT_KINDS)[number];

/** One ranked variant of a method eval, as the leaderboards show it. */
export type LeaderRef = { label: string; href: string; score: string };

/** The data of each kind. */
export type SiteEventData = {
  /** new_eval_suite: the suite's slug. */
  suite?: string;
  /** new_eval_version: the version's changes (Markdown). */
  changes?: string;
  /** new_method: the variants that came with it (the feed shows the public ones). */
  variants?: { slug: string; label: string }[];
  /** new_method_eval_runs: each variant's new results on a model (its Hub name). */
  runs?: EvalRun[];
  /** new_leader: the eval's score column, and the #1 before and after. */
  metric?: string;
  old?: LeaderRef;
  new?: LeaderRef;
  /** eval_data_fix: the ids of the known errors (`eval_sample_issue`) that staff confirmed. */
  issues?: string[];
};

export type SiteEventInput = {
  key: string;
  kind: SiteEventKind;
  occurredAt: Date;
  modelKey?: string;
  evalSlug?: string;
  evalVersion?: string;
  methodSlug?: string;
  variantSlug?: string;
  title: string;
  summary?: string | null;
  data?: SiteEventData;
  hidden?: boolean;
};

type Named = { displayName: string };

/** The key of a data fix's event: the eval version and a hash of its known errors. */
const dataFixKey = (slug: string, version: string, issues: string[]) =>
  `eval-data-fix:${slug}@${version}:${hash([...issues].sort().join('\n'))}`;

/** Known errors in an eval version's data that staff confirmed together (EVAL_KNOWN_ERRORS.md).
 * The feed tells what changed from the issues that are still confirmed. */
export function evalDataFixEvent(
  e: Named & { slug: string },
  version: string,
  issues: string[],
  at: Date,
): SiteEventInput {
  return {
    key: dataFixKey(e.slug, version, issues),
    kind: 'eval_data_fix',
    occurredAt: at,
    evalSlug: e.slug,
    evalVersion: version,
    title: e.displayName,
    data: { issues: [...issues].sort() },
  };
}

export function modelAuditedEvent(m: Named & { source: string; name: string }, at: Date): SiteEventInput {
  const modelKey = `${m.source}|${m.name}`;
  return { key: `model-audited:${modelKey}`, kind: 'model_audited', occurredAt: at, modelKey, title: m.displayName };
}

export function newEvalEvent(e: Named & { slug: string; summary?: string | null }, at: Date): SiteEventInput {
  return {
    key: `eval:${e.slug}`,
    kind: 'new_eval',
    occurredAt: at,
    evalSlug: e.slug,
    title: e.displayName,
    summary: e.summary ?? null,
  };
}

/** A new suite of evals. Its evals, new with it, have no events of their own. */
export function newEvalSuiteEvent(s: Named & { slug: string; summary?: string | null }, at: Date): SiteEventInput {
  return {
    key: `eval-suite:${s.slug}`,
    kind: 'new_eval_suite',
    occurredAt: at,
    title: s.displayName,
    summary: s.summary ?? null,
    data: { suite: s.slug },
  };
}

/** The key of a version's event. */
export const evalVersionKey = (slug: string, version: string) => `eval-version:${slug}@${version}`;

/** A new version. Its summary is the version's `whatsNew`; the feed falls back to its changes. */
export function newEvalVersionEvent(
  e: Named & { slug: string },
  v: { version: string; changes?: string | null; whatsNew?: string | null },
  at: Date,
): SiteEventInput {
  return {
    key: evalVersionKey(e.slug, v.version),
    kind: 'new_eval_version',
    occurredAt: at,
    evalSlug: e.slug,
    evalVersion: v.version,
    title: e.displayName,
    summary: v.whatsNew ?? null,
    data: v.changes ? { changes: v.changes } : {},
  };
}

export function newMethodEvent(
  m: Named & { slug: string; tagline?: string | null; summary?: string | null },
  variants: (Named & { slug: string })[],
  at: Date,
): SiteEventInput {
  return {
    key: `method:${m.slug}`,
    kind: 'new_method',
    occurredAt: at,
    methodSlug: m.slug,
    title: m.displayName,
    summary: m.tagline ?? m.summary ?? null,
    data: { variants: variants.map((v) => ({ slug: v.slug, label: v.displayName })) },
  };
}

export function newVariantEvent(
  m: Named & { slug: string },
  v: Named & { slug: string; summary?: string | null },
  at: Date,
): SiteEventInput {
  return {
    key: `variant:${m.slug}/${v.slug}`,
    kind: 'new_variant',
    occurredAt: at,
    methodSlug: m.slug,
    variantSlug: v.slug,
    title: `${m.displayName}: ${v.displayName}`,
    summary: v.summary ?? null,
  };
}

/** A variant (by method and slug) with results on a model (`subject`, its Hub name). */
export type EvalRun = { method: string; variant: string; subject: string };

/** A short hash of `text` (32-bit FNV-1a), for event keys. */
function hash(text: string) {
  let h = 0x811c9dc5;
  for (const c of text) h = Math.imul(h ^ c.codePointAt(0)!, 0x01000193) >>> 0;
  return h.toString(16).padStart(8, '0');
}

/** The key of a batch's event: the eval and a hash of the runs. */
const runsKey = (slug: string, h: string) => `method-eval-runs:${slug}:${h}`;

/**
 * Later runs that join an earlier batch's event instead of getting their own: the hash of the
 * earlier batch's key, and the models whose new runs join it. The event keeps its key and date; its
 * runs and title gain the new ones.
 */
export const JOINED_RUN_BATCHES: { hash: string; subjects: string[] }[] = [
  // Veeraraju's lenses: QwQ-32B (2026-12-15) joins the gemma-3, Llama 3.3, Mistral Small 3.1 and
  // Qwen3.5-27B runs (2026-12-11).
  { hash: '92cc05ab', subjects: ['Qwen/QwQ-32B'] },
];

const byRun = (a: EvalRun, b: EvalRun) =>
  a.subject.localeCompare(b.subject) || a.method.localeCompare(b.method) || a.variant.localeCompare(b.variant);

/** A batch of new runs on a method eval: variants that were there before got results on models
 * that had none of them. Keyed by the eval and the runs, so a later batch gets its own event,
 * unless it joins an earlier one (`JOINED_RUN_BATCHES`): then the event has the key of that one,
 * with its `stored` runs and the new ones. */
export function newMethodEvalRunsEvent(
  e: Named & { slug: string },
  runs: EvalRun[],
  at: Date,
  stored: Map<string, EvalRun[]> = new Map(),
): SiteEventInput {
  const joins = JOINED_RUN_BATCHES.find((j) => runs.every((r) => j.subjects.includes(r.subject)));
  const key = joins
    ? runsKey(e.slug, joins.hash)
    : runsKey(e.slug, hash(runs.map((r) => `${r.method}/${r.variant}|${r.subject}`).join('\n')));
  const all = new Map(
    [...(joins ? (stored.get(key) ?? []) : []), ...runs].map((r) => [`${r.method}/${r.variant}|${r.subject}`, r]),
  );
  const list = [...all.values()].sort(byRun);
  const subjects = [...new Set(list.map((r) => r.subject))];
  return {
    key,
    kind: 'new_method_eval_runs',
    occurredAt: at,
    evalSlug: e.slug,
    title: `${e.displayName}: ${subjects.map((s) => s.split('/').pop()).join(', ')}`,
    data: { runs: list },
  };
}

/** The #1 of each method eval, by eval slug. */
export type MethodLeaders = Map<string, { label: string; metric: string; leader: LeaderRef }>;

/** The method evals whose #1 changed from `before` to `after`. An eval with no #1 before (a new
 * eval, or its first results) is left out: its new-eval event tells it. */
export function leaderChanges(before: MethodLeaders, after: MethodLeaders, at: Date): SiteEventInput[] {
  const out: SiteEventInput[] = [];
  for (const [slug, now] of after) {
    const was = before.get(slug);
    if (!was || was.leader.href === now.leader.href) continue;
    out.push({
      key: `leader:${slug}:${was.leader.href}>${now.leader.href}`,
      kind: 'new_leader',
      occurredAt: at,
      evalSlug: slug,
      title: now.label,
      data: { metric: now.metric, old: was.leader, new: now.leader },
    });
  }
  return out;
}

type EvalLike = Named & { id: string; slug: string; summary?: string | null; suiteId?: string | null };
type SuiteLike = Named & { id: string; slug: string; summary?: string | null };
type VersionLike = {
  id: string;
  evalId: string;
  version: string;
  status: string;
  changes?: string | null;
  whatsNew?: string | null;
};
type MethodLike = Named & { id: string; slug: string; tagline?: string | null; summary?: string | null };
type VariantLike = Named & { methodId: string; slug: string; summary?: string | null };

/**
 * The events of an eval import: each new suite, each new eval that is not in a new suite, and each
 * version that is published now (new, or a draft before) of an eval that had another version
 * already. `created`: the new evals. `written`: the versions that the import creates or updates.
 * `old`: the versions in the database before it. `suites`: the new suites (one event each, for them
 * and their evals).
 */
export function evalEvents(
  created: EvalLike[],
  written: VersionLike[],
  old: VersionLike[],
  evals: EvalLike[],
  at: Date,
  suites: SuiteLike[] = [],
): SiteEventInput[] {
  const fresh = new Set(created.map((e) => e.id));
  const newSuites = new Set(suites.map((s) => s.id));
  const inNewSuite = new Set(evals.filter((e) => e.suiteId && newSuites.has(e.suiteId)).map((e) => e.id));
  const before = new Map(old.map((v) => [v.id, v]));
  const out = [
    ...suites.map((s) => newEvalSuiteEvent(s, at)),
    ...created.filter((e) => !inNewSuite.has(e.id)).map((e) => newEvalEvent(e, at)),
  ];
  for (const v of written) {
    if (v.status !== 'published' || fresh.has(v.evalId) || inNewSuite.has(v.evalId)) continue;
    if (before.get(v.id)?.status === 'published') continue;
    if (!old.some((x) => x.evalId === v.evalId && x.id !== v.id)) continue;
    const e = evals.find((x) => x.id === v.evalId);
    if (e) out.push(newEvalVersionEvent(e, v, at));
  }
  return out;
}

/** The events of a method import: each new method with its new variants, and each new variant of
 * a method that was there before. The feed shows only public ones. */
export function methodEvents(
  created: MethodLike[],
  newVariants: VariantLike[],
  methods: MethodLike[],
  at: Date,
): SiteEventInput[] {
  const fresh = new Set(created.map((m) => m.id));
  const out = created.map((m) =>
    newMethodEvent(
      m,
      newVariants.filter((v) => v.methodId === m.id),
      at,
    ),
  );
  for (const v of newVariants) {
    const m = methods.find((x) => x.id === v.methodId);
    if (m && !fresh.has(m.id)) out.push(newVariantEvent(m, v, at));
  }
  return out;
}

/** A variant's results on a model (`subject`, its Hub name) on a method eval (of any version). */
export type RunOn = { evalId: string; variantId: string; subject: string };

/**
 * The events of a method import for new runs on method evals: for each eval that had results
 * before, the variants that were there before and have results now on a model that had none of
 * them on the eval. New evals, methods and variants have their own events. `before` and `after`:
 * the results in the database before and after the import; `fresh`: the ids of the methods and
 * variants that the import creates; `stored`: the runs of the run events in the database, by key, for
 * a batch that joins one of them.
 */
export function methodEvalRunsEvents(
  before: RunOn[],
  after: RunOn[],
  evals: (Named & { id: string; slug: string })[],
  methods: MethodLike[],
  variants: (VariantLike & { id: string })[],
  fresh: Set<string>,
  at: Date,
  stored: Map<string, EvalRun[]> = new Map(),
): SiteEventInput[] {
  const key = (r: RunOn) => `${r.evalId}|${r.variantId}|${r.subject}`;
  const had = new Set(before.map(key));
  const ran = new Set(before.map((r) => r.evalId));
  const found = new Map<string, Map<string, EvalRun>>();
  for (const r of after) {
    if (had.has(key(r)) || !ran.has(r.evalId)) continue;
    const v = variants.find((x) => x.id === r.variantId);
    const m = v && methods.find((x) => x.id === v.methodId);
    if (!v || !m || fresh.has(v.id) || fresh.has(m.id)) continue;
    const runs = found.get(r.evalId) ?? new Map<string, EvalRun>();
    found.set(r.evalId, runs.set(key(r), { method: m.slug, variant: v.slug, subject: r.subject }));
  }
  return [...found].flatMap(([evalId, runs]) => {
    const e = evals.find((x) => x.id === evalId);
    return e ? [newMethodEvalRunsEvent(e, [...runs.values()].sort(byRun), at, stored)] : [];
  });
}

const toRow = (e: SiteEventInput): Prisma.SiteEventCreateManyInput => ({
  ...e,
  data: (e.data ?? {}) as Prisma.InputJsonValue,
});

/** Adds the events whose key is new. Returns how many it added. */
export async function recordSiteEvents(db: Pick<PrismaClient, 'siteEvent'>, events: SiteEventInput[]): Promise<number> {
  if (!events.length) return 0;
  const { count } = await db.siteEvent.createMany({ data: events.map(toRow), skipDuplicates: true });
  return count;
}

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
  eval_data_fix: 'Evaluation Data Fix',
};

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
