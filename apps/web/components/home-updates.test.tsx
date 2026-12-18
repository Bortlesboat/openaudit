import type { SiteFeedEntry } from '@/lib/server/site-events';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SiteFeedRow } from './home-updates';

vi.mock('@/components/link', () => ({
  default: ({ href, children, ...p }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...p}>
      {children}
    </a>
  ),
}));

const base = { key: 'k', date: '2026-11-03', href: '/evaluations/ev', title: 'Eval' };

describe('SiteFeedRow', () => {
  it('shows a new version with its eval link, version, authors and changes', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_eval_version',
      eval: 'ev',
      version: '2026-10.1',
      by: 'Gurnee et al.',
      text: 'New runs.',
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('New Evaluation Version')).toBeTruthy();
    const link = screen.getByRole('link', { name: 'Eval' });
    expect(link.getAttribute('href')).toBe('/evaluations/ev');
    expect(link.hasAttribute('data-row-link')).toBe(true);
    expect(screen.getByText('2026-10.1')).toBeTruthy();
    expect(screen.getByText('Gurnee et al.')).toBeTruthy();
    expect(screen.getByText('New runs.')).toBeTruthy();
  });

  it('shows a top 3 with the metric, scores and changes', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_eval_version',
      eval: 'ev',
      version: '2',
      top: {
        metric: 'Recall@10',
        rows: [
          { label: 'J++ Lens', href: '/methods/l/jpp', score: '0.610', change: '+0.034', better: true },
          { label: 'R-Lens', href: '/methods/l/r', score: '0.580', change: '−0.010', better: false },
          { label: 'Logit Lens', href: '/methods/l/logit', score: '0.400' },
        ],
      },
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('Recall@10')).toBeTruthy();
    expect(
      screen.getAllByRole('row').map((tr) => [...tr.querySelectorAll('[role=cell]')].map((td) => td.textContent)),
    ).toEqual([
      ['🥇', 'J++ Lens', '0.610', '+0.034'],
      ['🥈', 'R-Lens', '0.580', '−0.010'],
      ['🥉', 'Logit Lens', '0.400', ''],
    ]);
    expect(screen.getByText('+0.034').className).toContain('emerald');
    expect(screen.getByText('−0.010').className).toContain('rose');
  });

  it('shows a model audited with its evaluations, Deploymeter score and flagged chats', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'model_audited',
      href: '/org/model',
      title: 'Model',
      audit: { evals: 13, meter: 30, judges: null, flagged: 978 },
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('Ran 13 Evaluations')).toBeTruthy();
    expect(screen.getByText(/978 Flagged Chats/)).toBeTruthy();
    expect(screen.getAllByTitle(/Deploymeter: 30 of 100/).length).toBeGreaterThan(0);
  });

  it('shows who made a version after the eval authors', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_eval_version',
      eval: 'ev',
      version: '2',
      by: 'Gurnee et al.',
      versionBy: 'Leslie Osei-Anane',
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('Leslie Osei-Anane · Original by Gurnee et al.')).toBeTruthy();
  });

  it('shows an evaluation data fix with who found it', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'eval_data_fix',
      eval: 'ev',
      version: '2',
      foundBy: 'Jane Doe',
      text: 'Excluded 1 sample from the pass rates (label error).',
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('Evaluation Data Fix')).toBeTruthy();
    expect(screen.getByText('Found by Jane Doe')).toBeTruthy();
  });

  it('shows who submitted a variant after its authors', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_variant',
      by: 'Vafaii et al.',
      submittedBy: 'David Chanin',
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('Vafaii et al. · Submitted by David Chanin')).toBeTruthy();
  });

  it('shows a new leader with the new and old #1, not their scores', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_leader',
      eval: 'ev',
      new: { label: 'JumpReLU', href: '/methods/sae/jumprelu', score: '0.910' },
      old: { label: 'TopK', href: '/methods/sae/topk', score: '0.900' },
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByRole('link', { name: 'JumpReLU' }).getAttribute('href')).toBe('/methods/sae/jumprelu');
    expect(screen.getByRole('link', { name: 'TopK' })).toBeTruthy();
    expect(screen.queryByText(/0\.9/)).toBeNull();
  });

  it('shows a new method with links to its variants', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_method',
      href: '/methods/lenses',
      title: 'Lenses',
      variants: [
        { label: 'Logit Lens', href: '/methods/lenses/logit', medals: [] },
        { label: 'J++ Lens', href: '/methods/lenses/jpp', medals: [1, 2] },
      ],
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByRole('link', { name: 'Lenses' }).getAttribute('href')).toBe('/methods/lenses');
    expect(screen.getByRole('link', { name: 'J++ Lens' }).getAttribute('href')).toBe('/methods/lenses/jpp');
    expect(screen.getByText('🥇🥈')).toBeTruthy();
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Logit Lens', 'J++ Lens🥇🥈']);
  });

  it('shows a new variant with its place on each eval, and its text in full', () => {
    const text = 'A long summary. '.repeat(20).trim();
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_variant',
      href: '/methods/probes/dyl',
      title: 'DYL',
      text,
      method: { label: 'Probes', href: '/methods/probes' },
      results: [
        { slug: 'liars', label: 'Liars', place: 1, of: 6 },
        { slug: 'spies', label: 'Spies', place: 5, of: 9 },
      ],
    };
    render(<SiteFeedRow entry={e} />);
    expect(screen.getByText(text).className).not.toContain('line-clamp');
    const items = screen.getAllByRole('listitem');
    expect(items.map((li) => li.textContent)).toEqual(['Liars🥇', 'Spies5th of 9']);
    expect(screen.getByRole('link', { name: 'Liars' }).getAttribute('href')).toBe('/evaluations/liars');
  });

  it("shows a variant's method, and what a new methods eval evaluates, beside the title", () => {
    const variant: SiteFeedEntry = {
      ...base,
      kind: 'new_variant',
      href: '/methods/probes/dyl',
      title: 'DYL',
      method: { label: 'Probes', href: '/methods/probes' },
    };
    const { unmount } = render(<SiteFeedRow entry={variant} />);
    const title = screen.getByRole('link', { name: 'DYL' }).parentElement!;
    expect(title.textContent).toBe('DYLProbes');
    unmount();
    const ev: SiteFeedEntry = {
      ...base,
      kind: 'new_eval',
      eval: 'ev',
      subject: 'method',
      for: [{ label: 'Workspace Lenses', href: '/methods/workspace-lenses' }],
    };
    render(<SiteFeedRow entry={ev} />);
    expect(screen.getByRole('link', { name: 'Workspace Lenses' }).getAttribute('href')).toBe(
      '/methods/workspace-lenses',
    );
    expect(screen.getByRole('link', { name: 'Eval' }).parentElement!.textContent).toBe('EvalWorkspace Lenses');
  });

  it('shows new runs on a method eval as a table: variants by models, each model opening its run', () => {
    const e: SiteFeedEntry = {
      ...base,
      kind: 'new_method_eval_runs',
      href: '/evaluations/workspace-lens-readout',
      title: 'Workspace Lens Readout',
      eval: 'workspace-lens-readout',
      subject: 'method',
      by: 'Veeraraju',
      runs: [
        {
          label: 'Mistral Small 3.1',
          href: '/mistralai/Mistral-Small-3.1-24B-Instruct-2503',
          runHref: '/runs/abc',
          places: [
            { label: 'J++ Lens', href: '/methods/workspace-lenses/jpp-lens', place: 1, of: 4 },
            { label: 'R-Lens', href: '/methods/workspace-lenses/r-lens', place: 2, of: 4 },
            { label: 'Jacobian Lens', href: '/methods/workspace-lenses/jacobian-lens', place: 3, of: 4 },
            { label: 'Logit Lens', href: '/methods/workspace-lenses/logit-lens', place: 4, of: 4 },
          ],
        },
        {
          label: 'gemma-3-27b-it',
          places: [
            { label: 'J++ Lens', href: '/methods/workspace-lenses/jpp-lens', place: 1, of: 2 },
            { label: 'Logit Lens', href: '/methods/workspace-lenses/logit-lens', place: 2, of: 2 },
          ],
        },
      ],
    };
    const { container } = render(<SiteFeedRow entry={e} />);
    expect(screen.getByText('New Method Evaluation Runs')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Workspace Lens Readout' }).getAttribute('href')).toBe(
      '/evaluations/workspace-lens-readout',
    );
    expect(screen.getByText('Veeraraju')).toBeTruthy();
    const table = screen.getByRole('table', { name: 'Runs' });
    const rows = [...table.querySelectorAll('tr')].map((tr) => [...tr.children].map((c) => c.textContent));
    expect(rows).toEqual([
      ['Variant', 'Mistral Small 3.1', 'gemma-3-27b-it'],
      ['J++ Lens', '🥇', '🥇'],
      ['R-Lens', '🥈', '–'],
      ['Jacobian Lens', '🥉', '–'],
      ['Logit Lens', '4th', '🥈'],
    ]);
    expect(screen.getByRole('link', { name: 'Mistral Small 3.1' }).getAttribute('href')).toBe('/runs/abc');
    expect(container.querySelector('[aria-label=Runs] th a[href^="/mistralai"]')).toBeNull();
  });
});
