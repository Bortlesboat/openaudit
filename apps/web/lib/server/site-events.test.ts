import { describe, expect, it, vi } from 'vitest';

const db = vi.hoisted(() => ({
  siteEvent: { findMany: vi.fn() },
  model: { findMany: vi.fn() },
  eval: { findMany: vi.fn() },
  method: { findMany: vi.fn() },
  evalVersion: { findMany: vi.fn() },
  methodArtifact: { findMany: vi.fn() },
  evalRun: { findMany: vi.fn().mockResolvedValue([]) },
  evalSampleIssue: { findMany: vi.fn().mockResolvedValue([]) },
  $queryRaw: vi.fn(),
}));
vi.mock('@/lib/db', () => ({ prisma: db }));
vi.mock('@/lib/server/methods', () => ({ getEvalBoard: vi.fn() }));
vi.mock('@/lib/server/snippet-feed', () => ({
  snippetFeed: vi.fn(async () => [
    { href: '/org/model', evals: [{}, {}], meter: 40, judges: null, counts: { high: 1, medium: 2, low: 3 } },
  ]),
}));
vi.mock('@/lib/server/ttl-cache', () => ({ ttlCache: (load: () => unknown) => load }));
const bench = (slug: string, hrefs: string[]) => ({
  slug,
  label: slug.toUpperCase(),
  href: `/evaluations/${slug}`,
  topic: null,
  metric: 'AUROC',
  ranked: hrefs.map((href, i) => ({ label: href, href, score: `0.${9 - i}`, bar: null })),
});
vi.mock('@/lib/server/method-benchmarks', () => ({
  loadMethodBenchmarks: vi.fn(),
  methodBenchmarks: vi.fn(async () => [
    bench('b1', ['/methods/probes/x', '/methods/probes/dyl']),
    bench('b2', ['/methods/probes/dyl', '/methods/probes/x']),
    bench('b3', ['/methods/probes/dyl', '/methods/probes/z']),
    bench('solo', ['/methods/probes/dyl']),
  ]),
}));

const { dataFixText, siteFeedPage, variantResults } = await import('./site-events');
const { getEvalBoard } = await import('@/lib/server/methods');
const { valueKey } = await import('@/lib/methods');

let n = 0;
const event = (kind: string, refs: Record<string, string>, data: object = {}, at = '2026-11-03T10:00:00Z') => ({
  id: `id${++n}`,
  kind,
  occurredAt: new Date(at),
  modelKey: null,
  evalSlug: null,
  evalVersion: null,
  methodSlug: null,
  variantSlug: null,
  title: 'stored title',
  summary: null as string | null,
  data,
  ...refs,
});

/** The rows that the public sees: a model, an eval and a method with one public variant. */
function rows(events: ReturnType<typeof event>[]) {
  db.siteEvent.findMany.mockResolvedValue(events);
  db.model.findMany.mockResolvedValue([{ source: 'hf', name: 'org/model', displayName: 'Model' }]);
  db.eval.findMany.mockResolvedValue([
    { slug: 'ev', displayName: 'Eval', summary: 'An eval.', subjects: ['model'], maintainers: [{ name: 'Lab' }] },
    { slug: 'b1', displayName: 'B1', summary: null, subjects: ['method'] },
    { slug: 'mx', displayName: 'MX', summary: null, subjects: ['method'] },
  ]);
  // Each version of `ev` has a run, at the events' time.
  db.$queryRaw.mockResolvedValue(
    ['1', '2', '3'].map((version) => ({ slug: 'ev', version, first: new Date('2026-11-03T10:00:00Z') })),
  );
  db.method.findMany.mockResolvedValue([
    {
      slug: 'probes',
      displayName: 'Probes',
      tagline: 'Read activations.',
      summary: 'Long.',
      credits: [],
      variants: [
        { slug: 'x', displayName: 'X', summary: null, credits: [] },
        { slug: 'dyl', displayName: 'DYL', summary: null, credits: [{ name: 'Cooney et al.' }] },
      ],
    },
  ]);
  // Version 3 is by someone other than the eval's authors.
  const version = (v: string, credits: object[] = []) => ({
    id: `v${v}`,
    evalId: 'e',
    version: v,
    status: 'published',
    scores: [],
    metrics: [],
    credits,
    eval: { slug: 'ev' },
    ...Object.fromEntries(
      ['releasedDate', 'changes', 'whatsNew', 'whatsNewMetric', 'dataset', 'runner', 'sampleTerms', 'methodSetup'].map(
        (k) => [k, null],
      ),
    ),
  });
  db.evalVersion.findMany.mockResolvedValue([version('2'), version('3', [{ name: 'Sam', url: 'https://x' }])]);
}

describe('siteFeedPage', () => {
  it('builds each kind with names and links from the rows now', async () => {
    rows([
      event('model_audited', { modelKey: 'hf|org/model' }),
      event('new_eval', { evalSlug: 'ev' }),
      event('new_eval_version', { evalSlug: 'ev', evalVersion: '2' }, { changes: 'Adds **more** [samples](/x).' }),
      {
        ...event('new_eval_version', { evalSlug: 'ev', evalVersion: '3' }, { changes: 'New runs.' }),
        summary: 'A new metric.',
      },
      event(
        'new_method',
        { methodSlug: 'probes' },
        { variants: [{ slug: 'x' }, { slug: 'dyl' }, { slug: 'private-one' }] },
      ),
      event('new_variant', { methodSlug: 'probes', variantSlug: 'dyl' }),
      event(
        'new_leader',
        { evalSlug: 'ev' },
        {
          metric: 'AUROC',
          old: { label: 'A', href: '/a', score: '0.8' },
          new: { label: 'B', href: '/b', score: '0.9' },
        },
      ),
    ]);
    const { entries, more } = await siteFeedPage(0);
    expect(more).toBe(false);
    expect(entries).toMatchObject([
      {
        kind: 'model_audited',
        title: 'Model',
        href: '/org/model',
        date: '2026-11-03',
        audit: { evals: 2, meter: 40, judges: null, flagged: 6 },
      },
      { kind: 'new_eval', title: 'Eval', eval: 'ev', href: '/evaluations/ev', by: 'Lab', text: 'An eval.' },
      { kind: 'new_eval_version', version: '2', by: 'Lab', versionBy: undefined, text: 'Adds more samples.' },
      { kind: 'new_eval_version', version: '3', by: 'Lab', versionBy: 'Sam', text: 'A new metric.' },
      {
        kind: 'new_method',
        href: '/methods/probes',
        text: 'Read activations.',
        // Both have a gold; DYL has more medals, so it comes first.
        variants: [
          { label: 'DYL', href: '/methods/probes/dyl', medals: [1, 1, 2] },
          { label: 'X', href: '/methods/probes/x', medals: [1, 2] },
        ],
      },
      {
        kind: 'new_variant',
        title: 'DYL',
        by: 'Cooney et al.',
        method: { label: 'Probes', href: '/methods/probes' },
        results: [
          { slug: 'b2', label: 'B2', place: 1, of: 2 },
          { slug: 'b3', label: 'B3', place: 1, of: 2 },
          { slug: 'b1', label: 'B1', place: 2, of: 2 },
        ],
      },
      { kind: 'new_leader', new: { label: 'B' }, old: { label: 'A' } },
    ]);
  });

  it('leaves out events whose model, eval, method or variant the public does not see', async () => {
    rows([
      event('model_audited', { modelKey: 'hf|org/hidden' }),
      event('new_eval', { evalSlug: 'unlisted' }),
      event('new_method', { methodSlug: 'unlisted' }),
      event('new_variant', { methodSlug: 'probes', variantSlug: 'private-one' }),
      event('new_eval', { evalSlug: 'ev' }),
    ]);
    const { entries } = await siteFeedPage(0);
    expect(entries.map((e) => e.kind)).toEqual(['new_eval']);
    expect(db.siteEvent.findMany.mock.calls.at(-1)![0].where.hidden).toBe(false);
  });

  it('shows a new eval or version from its first run, and a method eval once it ranks a variant', async () => {
    rows([
      event('new_eval_version', { evalSlug: 'ev', evalVersion: '9' }, {}, '2026-11-05T00:00:00Z'),
      event('new_eval', { evalSlug: 'ev' }, {}, '2026-11-04T00:00:00Z'),
      event('new_eval', { evalSlug: 'b1' }, {}, '2026-11-02T00:00:00Z'),
      event('new_eval', { evalSlug: 'mx' }, {}, '2026-11-02T00:00:00Z'),
      event('new_eval_version', { evalSlug: 'mx', evalVersion: '2' }, {}, '2026-11-02T00:00:00Z'),
      event('model_audited', { modelKey: 'hf|org/model' }, {}, '2026-11-01T00:00:00Z'),
    ]);
    db.$queryRaw.mockResolvedValue([
      { slug: 'ev', version: '1', first: new Date('2026-10-20T00:00:00Z') },
      { slug: 'ev', version: '2', first: new Date('2026-10-10T00:00:00Z') },
      { slug: 'mx', version: '2', first: new Date('2026-10-30T00:00:00Z') },
    ]);
    const { entries } = await siteFeedPage(0);
    // Version 9 has no run; `ev` shows at its first run (of version 2), after the model. `mx` ranks
    // no variant, but its version 2 has a run, and so has the eval.
    expect(entries.map((e) => [e.kind, e.title, e.date])).toEqual([
      ['new_eval', 'B1', '2026-11-02'],
      ['model_audited', 'Model', '2026-11-01'],
      ['new_eval', 'MX', '2026-10-30'],
      ['new_eval_version', 'MX', '2026-10-30'],
      ['new_eval', 'Eval', '2026-10-10'],
    ]);
  });

  it("shows new runs on a method eval: each model with its variants' places, and the fitters", async () => {
    rows([
      event(
        'new_method_eval_runs',
        { evalSlug: 'b1' },
        {
          runs: [
            { method: 'probes', variant: 'dyl', subject: 'org/model' },
            { method: 'probes', variant: 'x', subject: 'org/model' },
            { method: 'probes', variant: 'x', subject: 'org/new' },
            { method: 'probes', variant: 'private-one', subject: 'org/new' },
          ],
        },
      ),
    ]);
    // b1's newest version, with a headline metric.
    db.evalVersion.findMany.mockImplementation(async ({ where }: { where: { eval: { slug?: string } } }) =>
      where.eval.slug === 'b1'
        ? [
            {
              id: 'b1v',
              evalId: 'b1e',
              version: '1',
              status: 'published',
              scores: [],
              metrics: [{ key: 'auroc', displayName: 'AUROC', direction: 'higher_is_better', headline: true }],
              credits: [],
            },
          ]
        : [],
    );
    const key = valueKey('b1', 'auroc');
    const variant = (id: string, slug: string) => ({ id, slug, baseline: false, method: { slug: 'probes' } });
    vi.mocked(getEvalBoard).mockResolvedValue({
      variants: [variant('vx', 'x'), variant('vd', 'dyl')],
      artifacts: [
        { id: 'a1', variantId: 'vx', subject: 'org/model', values: { [key]: 0.5 } },
        { id: 'a2', variantId: 'vd', subject: 'org/model', values: { [key]: 0.7 } },
        { id: 'a3', variantId: 'vx', subject: 'org/new', values: { [key]: 0.9 } },
      ],
    } as unknown as Awaited<ReturnType<typeof getEvalBoard>>);
    const art = (subject: string, slug: string, displayName: string, credits: object[]) => ({
      subject,
      credits,
      variant: { slug, displayName, method: { slug: 'probes', displayName: 'Linear Probes' } },
    });
    db.methodArtifact.findMany.mockResolvedValue([
      art('org/model', 'x', 'X', [{ name: 'Veeraraju' }]),
      art('org/model', 'dyl', 'DYL', [{ name: 'Veeraraju' }]),
      art('org/new', 'x', 'X', [{ name: 'Sam' }]),
    ]);
    const { entries } = await siteFeedPage(0);
    expect(entries).toEqual([
      expect.objectContaining({
        kind: 'new_method_eval_runs',
        title: 'B1',
        eval: 'b1',
        href: '/evaluations/b1',
        subject: 'method',
        by: 'Veeraraju, Sam',
        runs: [
          {
            label: 'Model',
            href: '/org/model',
            places: [
              { label: 'DYL', href: '/methods/probes/dyl', place: 1, of: 2 },
              { label: 'X', href: '/methods/probes/x', place: 2, of: 2 },
            ],
          },
          { label: 'new', places: [{ label: 'X', href: '/methods/probes/x', place: 1, of: 1 }] },
        ],
      }),
    ]);
  });

  it('tells a data fix from its issues that are still confirmed, and who found them', async () => {
    rows([
      event('eval_data_fix', { evalSlug: 'ev', evalVersion: '2' }, { issues: ['i1', 'i2', 'i3'] }),
      event('eval_data_fix', { evalSlug: 'ev', evalVersion: '2' }, { issues: ['gone'] }),
    ]);
    const jane = { name: 'Jane', url: 'https://jane.example' };
    db.evalSampleIssue.findMany.mockResolvedValue([
      { id: 'i1', kind: 'label_error', effect: 'exclude', credits: [jane] },
      { id: 'i2', kind: 'other', effect: 'note', credits: [jane] },
      { id: 'i3', kind: 'other', effect: 'note', credits: [] },
    ]);
    const { entries } = await siteFeedPage(0);
    expect(db.evalSampleIssue.findMany).toHaveBeenCalledWith(
      expect.objectContaining({ where: { id: { in: ['i1', 'i2', 'i3', 'gone'] }, status: 'confirmed' } }),
    );
    expect(entries).toEqual([
      expect.objectContaining({
        kind: 'eval_data_fix',
        title: 'Eval',
        eval: 'ev',
        version: '2',
        href: '/evaluations/ev/known-errors',
        foundBy: 'Jane',
        text: 'Excluded 1 sample from the pass rates (label error). Added a note to 2 samples.',
      }),
    ]);
  });

  it('gives pages of `size` from `offset`', async () => {
    rows(Array.from({ length: 5 }, () => event('new_eval', { evalSlug: 'ev' })));
    const first = await siteFeedPage(0, 2);
    const last = await siteFeedPage(4, 2);
    expect([first.entries.length, first.more, last.entries.length, last.more]).toEqual([2, true, 1, false]);
  });
});

describe('dataFixText', () => {
  it('counts the excluded samples with their kinds, and the noted ones', () => {
    const x = (kind: string, effect = 'exclude') => ({ kind, effect });
    expect(dataFixText([x('label_error'), x('label_error'), x('missing_context')])).toBe(
      'Excluded 3 samples from the pass rates (label error, missing context).',
    );
    expect(dataFixText([x('other', 'note')])).toBe('Added a note to 1 sample.');
  });
});

describe('variantResults', () => {
  it('gives a baseline the place it would take, of the ranked ones and it', () => {
    const b = {
      slug: 'bench',
      label: 'Bench',
      href: '/evaluations/bench',
      topic: null,
      metric: 'Score',
      ranked: ['/a', '/b'].map((href) => ({ label: href, href, score: '1', bar: null })),
      baselines: [{ href: '/base', place: 2 }],
    };
    expect(variantResults([b], '/base')).toEqual([{ slug: 'bench', label: 'Bench', place: 2, of: 3, baseline: true }]);
    expect(variantResults([b], '/b')).toEqual([{ slug: 'bench', label: 'Bench', place: 2, of: 2 }]);
  });
  it('gives a variant with no artifacts at the default group its place at its own group', () => {
    const b = {
      slug: 'bench',
      label: 'Bench',
      href: '/evaluations/bench',
      topic: null,
      metric: 'Score',
      ranked: ['/a', '/b'].map((href) => ({ label: href, href, score: '1', bar: null })),
      elsewhere: [{ href: '/c', place: 2, of: 6, at: 'Target L0 25' }],
    };
    expect(variantResults([b], '/c')).toEqual([{ slug: 'bench', label: 'Bench', place: 2, of: 6, at: 'Target L0 25' }]);
    expect(variantResults([b], '/d')).toEqual([]);
  });
});
