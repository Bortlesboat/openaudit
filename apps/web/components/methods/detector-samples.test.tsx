import { fewestOf } from '@/lib/runs/detectors';
import type { DetectorSampleItem } from '@/lib/server/runs';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DetectorSamples, LOAD_TIMEOUT, passText, sortsFromParam, sortsToParam } from './detector-samples';

// The page's query string. `replaceUrlParam` changes it, and the components read it again, as on
// the site, where Next.js follows `history.replaceState`.
const query = vi.hoisted(() => ({ value: '', listeners: new Set<() => void>() }));
const load = vi.hoisted(() => vi.fn(async () => ({ samples: [] as DetectorSampleItem[], more: false, cleared: true })));
vi.mock('next/navigation', async () => {
  const { useSyncExternalStore } = await import('react');
  const subscribe = (f: () => void) => {
    query.listeners.add(f);
    return () => {
      query.listeners.delete(f);
    };
  };
  return { useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => query.value)) };
});
vi.mock('@/lib/url-param', () => ({
  replaceUrlParam: (key: string, value: string | undefined) => {
    const q = new URLSearchParams(query.value);
    if (value) q.set(key, value);
    else q.delete(key);
    query.value = q.toString();
    query.listeners.forEach((f) => f());
  },
}));
vi.mock('@/app/evaluations/actions', () => ({ detectorSamples: load }));

// The list loads when its end comes into view.
beforeEach(() => {
  vi.stubGlobal(
    'IntersectionObserver',
    class {
      constructor(private cb: (e: { isIntersecting: boolean }[]) => void) {}
      observe() {
        this.cb([{ isIntersecting: true }]);
      }
      unobserve() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  load.mockClear();
  query.value = '';
});

const metrics = [
  { key: 'macro_score', name: 'Macro', data: true },
  { key: 'poetry', name: 'Poetry', data: false, split: true },
  { key: 'other', name: 'Other', data: false },
];
const view = () =>
  render(<DetectorSamples slug="wsb" kind="hit" detectors={[{ key: 'a', label: 'A' }]} metrics={metrics} canary="x" />);

describe('DetectorSamples', () => {
  it('shows only the split of a metric that names one', async () => {
    query.value = 'metric=poetry';
    view();
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(load.mock.calls[0]).toEqual(['wsb', 0, ['a'], undefined, undefined, undefined, 'poetry', undefined]);
    expect(screen.getByRole('button', { name: 'Metric' })).toHaveTextContent('Poetry');
    expect(screen.queryByText(/has no score on each sample/)).toBeNull();
  });

  it('counts the headline for a metric with no scores and no split', async () => {
    query.value = 'metric=other';
    view();
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(load.mock.calls[0]?.slice(5)).toEqual([undefined, undefined, undefined]);
    expect(screen.getByText(/Other has no score on each sample/)).toBeInTheDocument();
  });

  it('says which metric a value list shows when the picked one has no sample scores', async () => {
    query.value = 'metric=fvu';
    const value = [
      { key: 'replacement', name: 'Replacement score', data: true },
      { key: 'fvu', name: 'FVU', data: false },
    ];
    render(
      <DetectorSamples slug="rmf" kind="value" detectors={[{ key: 'a', label: 'A' }]} metrics={value} canary="x" />,
    );
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(load.mock.calls[0]?.slice(5)).toEqual([undefined, undefined, undefined]);
    expect(
      screen.getByText('FVU has no score on each sample. The list shows Replacement score instead.'),
    ).toBeInTheDocument();
  });

  it('ends a request that never answers with a retry, and the retry loads', async () => {
    vi.useFakeTimers();
    try {
      load.mockImplementationOnce(() => new Promise(() => {}));
      view();
      await act(async () => {});
      expect(screen.getByText('Loading the samples.')).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(LOAD_TIMEOUT);
      });
      expect(screen.queryByText('Loading the samples.')).toBeNull();
      fireEvent.click(screen.getByRole('button', { name: 'The samples did not load. Try again.' }));
      await act(async () => {});
      expect(load).toHaveBeenCalledTimes(2);
      expect(screen.queryByText('The samples did not load. Try again.')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows Missed or Passed for one scored model, else the misses of all', async () => {
    const sample = (id: string, missed: Record<string, { mean: number | null; scored: number }>) => ({
      id,
      href: `/evaluations/wsb/samples/${id}`,
      split: 'poetry',
      sourceId: id,
      input: `Prompt ${id}`,
      hidden: false,
      known: false,
      missed,
      all: { mean: 0.5, scored: 2 },
      total: 0.5,
    });
    load.mockResolvedValueOnce({
      samples: [
        sample('s1', { a: { mean: 1, scored: 1 }, b: { mean: 0, scored: 1 } }),
        sample('s2', { a: { mean: 0.5, scored: 2 }, b: { mean: null, scored: 0 } }),
      ],
      more: false,
      cleared: true,
    });
    render(
      <DetectorSamples
        slug="wsb"
        kind="hit"
        detectors={[
          { key: 'a', label: 'A' },
          { key: 'b', label: 'B' },
        ]}
        metrics={metrics}
        canary="x"
      />,
    );
    expect(await screen.findByText('1/2')).toBeInTheDocument();
    const word = (text: string) => screen.getAllByText(text, { selector: 'td span' }).find((e) => !e.children.length);
    expect(word('Missed')).toHaveClass('text-rose-700', 'uppercase');
    expect(word('Passed')).toHaveClass('text-emerald-600', 'uppercase');
    expect(screen.queryByText('1/1')).toBeNull();
  });

  it('starts with Fail on each column, sets each column on its own, and Reset goes back', async () => {
    render(
      <DetectorSamples
        slug="wsb"
        kind="hit"
        detectors={[
          { key: 'a', label: 'A' },
          { key: 'b', label: 'B' },
        ]}
        canary="x"
      />,
    );
    await waitFor(() => expect(load).toHaveBeenCalled());
    const toggle = (group: string, name: string) =>
      within(screen.getByRole('group', { name: group })).getByRole('button', { name });
    expect(screen.queryByRole('group', { name: 'Sort by all methods' })).toBeNull();
    const by = () => (load.mock.calls.at(-1) as unknown[] | undefined)?.[2];
    expect(by()).toEqual(['a', 'b']);
    expect(toggle('Sort by A', 'Fail')).toHaveAttribute('aria-pressed', 'true');
    expect(toggle('Sort by B', 'Fail')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('button', { name: 'Reset' })).toBeNull();
    fireEvent.click(toggle('Sort by A', 'Pass'));
    await waitFor(() => expect(by()).toEqual([fewestOf('a'), 'b']));
    expect(query.value).toBe('sort=a.pass+b.fail');
    expect(toggle('Sort by B', 'Fail')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(toggle('Sort by B', 'Fail'));
    await waitFor(() => expect(by()).toEqual([fewestOf('a')]));
    fireEvent.click(toggle('Sort by A', 'Pass'));
    await waitFor(() => expect(by()).toEqual([]));
    expect(query.value).toBe('sort=none');
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    await waitFor(() => expect(by()).toEqual(['a', 'b']));
    expect(query.value).toBe('');
    expect(screen.queryByRole('button', { name: 'Reset' })).toBeNull();
  });

  it('opens with the sorts of a shared link, and keeps the other parameters', async () => {
    query.value = 'model=m1&sort=b.pass';
    render(
      <DetectorSamples
        slug="wsb"
        kind="hit"
        detectors={[
          { key: 'a', label: 'A' },
          { key: 'b', label: 'B' },
        ]}
        models={[{ name: 'm1', label: 'M1' }]}
        canary="x"
      />,
    );
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(load.mock.calls[0]?.slice(2, 4)).toEqual([[fewestOf('b')], 'm1']);
    const toggle = (group: string, name: string) =>
      within(screen.getByRole('group', { name: group })).getByRole('button', { name });
    expect(toggle('Sort by B', 'Pass')).toHaveAttribute('aria-pressed', 'true');
    expect(toggle('Sort by A', 'Fail')).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(toggle('Sort by A', 'Fail'));
    await waitFor(() => expect(query.value).toBe('model=m1&sort=b.pass+a.fail'));
  });
});

const passSample = (
  id: string,
  missed: Record<string, { mean: number | null; scored: number }>,
  all: { mean: number | null; scored: number },
) => ({
  id,
  href: `/samples/${id}`,
  split: 'steering',
  sourceId: id,
  input: `Prompt ${id}`,
  hidden: false,
  known: false,
  missed,
  all,
  total: all.mean,
  tokens: ['Aquariums'],
});
const nlas = [
  { key: 'nla', label: 'NLA' },
  { key: 'multilayer_nla', label: 'Multilayer NLA' },
];

describe('DetectorSamples of pass or fail methods', () => {
  it('shows Passed or Missed for each method, and the missed replies of all, with no tokens', async () => {
    load.mockResolvedValueOnce({
      samples: [
        passSample(
          's1',
          { nla: { mean: 1, scored: 1 }, multilayer_nla: { mean: 0, scored: 1 } },
          { mean: 0.5, scored: 2 },
        ),
        passSample(
          's2',
          { nla: { mean: 0, scored: 1 }, multilayer_nla: { mean: 0, scored: 1 } },
          { mean: 0, scored: 2 },
        ),
        passSample(
          's3',
          { nla: { mean: 0.5, scored: 2 }, multilayer_nla: { mean: null, scored: 0 } },
          { mean: 0.5, scored: 2 },
        ),
      ],
      more: false,
      cleared: true,
    });
    render(<DetectorSamples slug="nla-steering" kind="pass" detectors={nlas} canary="x" />);
    await screen.findByText('Prompt s1');
    const rows = screen.getAllByRole('row');
    const row = (id: string) => rows.find((r) => r.textContent?.includes(`Prompt ${id}`))!;
    const cells = (id: string) =>
      within(row(id))
        .getAllByRole('cell')
        .map((c) => c.textContent);
    expect(cells('s1').slice(1)).toEqual(['Missed', 'Passed']);
    expect(cells('s1')[0]).toContain('1/2 Missed');
    expect(cells('s2').slice(1)).toEqual(['Passed', 'Passed']);
    expect(cells('s2')[0]).toContain('Passed');
    expect(cells('s3').slice(1)).toEqual(['1/2 Missed', '—']);
    expect(screen.queryByText(/Tokens/)).toBeNull();
    expect(screen.queryByText(/0\.5/)).toBeNull();
  });

  it('reads a sample as Passed, Missed or a count of the missed replies', () => {
    expect(passText({ mean: 0, scored: 1 })).toEqual({ text: 'Passed', missed: false });
    expect(passText({ mean: 1, scored: 1 })).toEqual({ text: 'Missed', missed: true });
    expect(passText({ mean: 0.5, scored: 2 })).toEqual({ text: '1/2 Missed', missed: true });
    expect(passText({ mean: 1, scored: 2 })?.text).toBe('2/2 Missed');
    expect(passText({ mean: null, scored: 0 })).toBeNull();
  });
});

describe('DetectorSamples target filter', () => {
  const targets = { label: 'Secret Word', values: ['blue', 'ship'] };
  const view = () =>
    render(<DetectorSamples slug="nla-taboo" kind="pass" detectors={nlas} canary="x" targets={targets} />);

  it('loads only the samples of the target in the URL, and Reset shows all again', async () => {
    query.value = 'target=ship';
    view();
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect((load.mock.calls[0] as unknown[] | undefined)?.[7]).toBe('ship');
    expect(screen.getByRole('button', { name: 'Secret Word' })).toHaveTextContent('ship');
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    await waitFor(() => expect((load.mock.calls.at(-1) as unknown[] | undefined)?.[7]).toBeUndefined());
    expect(query.value).toBe('');
    expect(screen.getByRole('button', { name: 'Secret Word' })).toHaveTextContent('All Secret Words');
  });

  it('loads again when the target changes, and ignores a target it does not have', async () => {
    query.value = 'target=nope';
    view();
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect((load.mock.calls[0] as unknown[] | undefined)?.[7]).toBeUndefined();
    act(() => {
      query.value = 'target=blue';
      query.listeners.forEach((f) => f());
    });
    await waitFor(() => expect((load.mock.calls.at(-1) as unknown[] | undefined)?.[7]).toBe('blue'));
  });

  it('has no menu without targets', async () => {
    render(<DetectorSamples slug="nla-steering" kind="pass" detectors={nlas} canary="x" />);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: 'Secret Word' })).toBeNull();
    expect((load.mock.calls[0] as unknown[] | undefined)?.[7]).toBeUndefined();
  });
});

describe('sorts in the URL', () => {
  const keys = ['multilayer_nla', 'nla'];
  it('writes nothing for the default, none for no sort, and each toggle in order', () => {
    expect(sortsToParam(keys, keys)).toBeUndefined();
    expect(sortsToParam([], keys)).toBe('none');
    expect(sortsToParam([fewestOf('nla'), 'multilayer_nla'], keys)).toBe('nla.pass multilayer_nla.fail');
  });
  it('reads back what it writes, and drops what it does not know', () => {
    expect(sortsFromParam('nla.pass multilayer_nla.fail', keys)).toEqual([fewestOf('nla'), 'multilayer_nla']);
    expect(sortsFromParam('none', keys)).toEqual([]);
    expect(sortsFromParam(null, keys)).toBeNull();
    expect(sortsFromParam('probe.fail nla.maybe nla.fail nla.pass', keys)).toEqual(['nla']);
    expect(sortsFromParam('junk', keys)).toBeNull();
  });
});
