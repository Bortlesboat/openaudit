import { describe, expect, it, vi } from 'vitest';
import {
  evalDataFixEvent,
  evalEvents,
  leaderChanges,
  methodEvalRunsEvents,
  methodEvents,
  modelAuditedEvent,
  newEvalVersionEvent,
  recordSiteEvents,
  type MethodLeaders,
} from './site-events';

const AT = new Date('2026-12-08T12:00:00Z');

const board = (rows: [string, string, string][]): MethodLeaders =>
  new Map(
    rows.map(([slug, label, score]) => [
      slug,
      { label: slug.toUpperCase(), metric: 'Score', leader: { label, href: `/methods/m/${label}`, score } },
    ]),
  );

describe('leaderChanges', () => {
  it('gives an event for each eval whose #1 changed, with the old and new #1', () => {
    const before = board([
      ['a', 'topk', '0.80'],
      ['b', 'relu', '0.50'],
    ]);
    const after = board([
      ['a', 'jumprelu', '0.85'],
      ['b', 'relu', '0.55'],
    ]);
    const [e, ...rest] = leaderChanges(before, after, AT);
    expect(rest).toEqual([]);
    expect(e).toMatchObject({
      key: 'leader:a:/methods/m/topk>/methods/m/jumprelu',
      kind: 'new_leader',
      evalSlug: 'a',
      title: 'A',
      occurredAt: AT,
      data: {
        metric: 'Score',
        old: { label: 'topk', score: '0.80' },
        new: { label: 'jumprelu', score: '0.85' },
      },
    });
  });

  it('leaves out an eval with no #1 before', () => {
    expect(leaderChanges(board([]), board([['a', 'topk', '0.8']]), AT)).toEqual([]);
  });
});

describe('evalEvents', () => {
  const evals = [
    { id: 'e1', slug: 'old-eval', displayName: 'Old Eval' },
    { id: 'e2', slug: 'new-eval', displayName: 'New Eval', summary: 'Tests things.' },
  ];
  const v = (id: string, evalId: string, version: string, status = 'published', changes?: string) => ({
    id,
    evalId,
    version,
    status,
    changes,
  });
  const old = [v('v1', 'e1', '1'), v('v3', 'e1', '3', 'draft')];

  it('gives a new eval, but not its first version', () => {
    const out = evalEvents([evals[1]], [v('v9', 'e2', '1')], old, evals, AT);
    expect(out.map((e) => e.key)).toEqual(['eval:new-eval']);
    expect(out[0]).toMatchObject({ kind: 'new_eval', summary: 'Tests things.' });
  });

  it('gives a published version of an eval that had one, and a draft that is published now', () => {
    const out = evalEvents([], [v('v2', 'e1', '2', 'published', 'More samples.'), v('v3', 'e1', '3')], old, evals, AT);
    expect(out.map((e) => e.key)).toEqual(['eval-version:old-eval@2', 'eval-version:old-eval@3']);
    expect(out[0].data).toEqual({ changes: 'More samples.' });
  });

  it('gives nothing for a draft, or a version that was published before', () => {
    expect(evalEvents([], [v('v4', 'e1', '4', 'draft'), v('v1', 'e1', '1')], old, evals, AT)).toEqual([]);
  });

  it('gives one event for a new suite, and none for its evals or their versions', () => {
    const suite = { id: 's1', slug: 'bench', displayName: 'Bench', summary: 'Six evals.' };
    const inSuite = [...evals, { id: 'e3', slug: 'suite-eval', displayName: 'Suite Eval', suiteId: 's1' }];
    const out = evalEvents(
      [evals[1], inSuite[2]],
      [v('v9', 'e2', '1'), v('v5', 'e3', '1'), v('v6', 'e3', '2')],
      old,
      inSuite,
      AT,
      [suite],
    );
    expect(out.map((e) => e.key)).toEqual(['eval-suite:bench', 'eval:new-eval']);
    expect(out[0]).toMatchObject({
      kind: 'new_eval_suite',
      title: 'Bench',
      summary: 'Six evals.',
      data: { suite: 'bench' },
    });
  });
});

describe('methodEvents', () => {
  const probes = { id: 'm1', slug: 'probes', displayName: 'Probes', tagline: 'Read activations.' };
  const lenses = { id: 'm2', slug: 'lenses', displayName: 'Lenses' };
  const variant = (methodId: string, slug: string) => ({ methodId, slug, displayName: slug.toUpperCase() });

  it('gives a new method with its variants, and a new variant of an old method', () => {
    const out = methodEvents(
      [lenses],
      [variant('m2', 'logit'), variant('m2', 'jpp'), variant('m1', 'dyl')],
      [probes, lenses],
      AT,
    );
    expect(out).toMatchObject([
      {
        key: 'method:lenses',
        kind: 'new_method',
        data: {
          variants: [
            { slug: 'logit', label: 'LOGIT' },
            { slug: 'jpp', label: 'JPP' },
          ],
        },
      },
      { key: 'variant:probes/dyl', kind: 'new_variant', methodSlug: 'probes', variantSlug: 'dyl' },
    ]);
  });
});

describe('methodEvalRunsEvents', () => {
  const evals = [
    { id: 'e1', slug: 'readout', displayName: 'Workspace Lens Readout' },
    { id: 'e2', slug: 'swap', displayName: 'Workspace Probe Swap' },
    { id: 'e3', slug: 'brand-new', displayName: 'Brand New' },
  ];
  const lenses = { id: 'm2', slug: 'workspace-lenses', displayName: 'Workspace Lenses' };
  const variants = [
    { id: 'j', methodId: 'm2', slug: 'jacobian-lens', displayName: 'J-Lens' },
    { id: 'jpp', methodId: 'm2', slug: 'jpp-lens', displayName: 'J++ Lens' },
    { id: 'new', methodId: 'm2', slug: 'new-lens', displayName: 'New Lens' },
  ];
  const on = (evalId: string, variantId: string, subject: string) => ({ evalId, variantId, subject });
  const MISTRAL = 'mistralai/Mistral-Small-3.1-24B-Instruct-2503';
  const GEMMA = 'google/gemma-3-27b-it';
  const before = [
    on('e1', 'j', 'Qwen/Qwen3.6-27B'),
    on('e1', 'jpp', 'Qwen/Qwen3.6-27B'),
    on('e2', 'j', 'Qwen/Qwen3.6-27B'),
  ];

  it('gives one event for each eval with its new runs of old variants, by model', () => {
    const after = [
      ...before,
      on('e1', 'jpp', MISTRAL),
      on('e1', 'j', MISTRAL),
      on('e1', 'j', MISTRAL),
      on('e1', 'jpp', GEMMA),
      on('e1', 'new', GEMMA),
      on('e2', 'jpp', 'Qwen/Qwen3.6-27B'),
      on('e3', 'j', MISTRAL),
    ];
    const out = methodEvalRunsEvents(before, after, evals, [lenses], variants, new Set(['new']), AT);
    expect(out).toMatchObject([
      {
        kind: 'new_method_eval_runs',
        occurredAt: AT,
        evalSlug: 'readout',
        title: 'Workspace Lens Readout: gemma-3-27b-it, Mistral-Small-3.1-24B-Instruct-2503',
        data: {
          runs: [
            { method: 'workspace-lenses', variant: 'jpp-lens', subject: GEMMA },
            { method: 'workspace-lenses', variant: 'jacobian-lens', subject: MISTRAL },
            { method: 'workspace-lenses', variant: 'jpp-lens', subject: MISTRAL },
          ],
        },
      },
      {
        evalSlug: 'swap',
        data: { runs: [{ method: 'workspace-lenses', variant: 'jpp-lens', subject: 'Qwen/Qwen3.6-27B' }] },
      },
    ]);
    expect(out[0].key).toMatch(/^method-eval-runs:readout:[0-9a-f]{8}$/);
    expect(out[0].key).not.toBe(out[1].key);
  });

  it('joins a batch to the earlier event of JOINED_RUN_BATCHES: its key, its runs and the new ones', () => {
    const QWQ = 'Qwen/QwQ-32B';
    const key = 'method-eval-runs:readout:92cc05ab';
    const stored = new Map([[key, [{ method: 'workspace-lenses', variant: 'jpp-lens', subject: GEMMA }]]]);
    const after = [...before, on('e1', 'j', QWQ)];
    const [e, ...rest] = methodEvalRunsEvents(before, after, evals, [lenses], variants, new Set(), AT, stored);
    expect(rest).toEqual([]);
    expect(e).toMatchObject({
      key,
      title: 'Workspace Lens Readout: gemma-3-27b-it, QwQ-32B',
      data: {
        runs: [
          { method: 'workspace-lenses', variant: 'jpp-lens', subject: GEMMA },
          { method: 'workspace-lenses', variant: 'jacobian-lens', subject: QWQ },
        ],
      },
    });
    // A batch with another model keeps its own key.
    const mixed = methodEvalRunsEvents(
      before,
      [...after, on('e1', 'j', MISTRAL)],
      evals,
      [lenses],
      variants,
      new Set(),
      AT,
      stored,
    );
    expect(mixed[0].key).not.toBe(key);
  });

  it('gives nothing for a new method or when run again', () => {
    const after = [...before, on('e1', 'jpp', MISTRAL)];
    expect(methodEvalRunsEvents(before, after, evals, [lenses], variants, new Set(['m2']), AT)).toEqual([]);
    expect(methodEvalRunsEvents(after, after, evals, [lenses], variants, new Set(), AT)).toEqual([]);
  });
});

describe('event keys', () => {
  it('are the natural keys', () => {
    expect(modelAuditedEvent({ source: 'hf', name: 'a/b', displayName: 'B' }, AT).key).toBe('model-audited:hf|a/b');
    expect(newEvalVersionEvent({ slug: 'x', displayName: 'X' }, { version: '2' }, AT).key).toBe('eval-version:x@2');
  });

  it('key a data fix by its eval version and issues, in any order', () => {
    const e = { slug: 'x', displayName: 'X' };
    const a = evalDataFixEvent(e, '2', ['b', 'a'], AT);
    expect(a).toMatchObject({ kind: 'eval_data_fix', evalSlug: 'x', evalVersion: '2', data: { issues: ['a', 'b'] } });
    expect(a.key).toMatch(/^eval-data-fix:x@2:[0-9a-f]{8}$/);
    expect(evalDataFixEvent(e, '2', ['a', 'b'], AT).key).toBe(a.key);
    expect(evalDataFixEvent(e, '2', ['a'], AT).key).not.toBe(a.key);
  });
});

describe('recordSiteEvents', () => {
  it('skips events whose key is there already, and writes nothing for none', async () => {
    const createMany = vi.fn().mockResolvedValue({ count: 1 });
    const db = { siteEvent: { createMany } } as unknown as Parameters<typeof recordSiteEvents>[0];
    expect(await recordSiteEvents(db, [])).toBe(0);
    expect(createMany).not.toHaveBeenCalled();
    expect(await recordSiteEvents(db, [modelAuditedEvent({ source: 'hf', name: 'a/b', displayName: 'B' }, AT)])).toBe(
      1,
    );
    expect(createMany.mock.calls[0][0]).toMatchObject({ skipDuplicates: true, data: [{ data: {} }] });
  });
});
