import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ModelsMenu } from './models-menu';

vi.mock('@/components/link', () => ({
  default: ({ href, children, ...p }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...p}>
      {children}
    </a>
  ),
}));

const modelEval = (label: string) => ({
  label,
  slug: label.toLowerCase(),
  href: `/evaluations/${label.toLowerCase()}`,
  creator: null,
  topic: 'Agentic Misuse',
  models: 30,
  worst: [{ label: `${label} Worst`, href: '/a/w', score: '0.9', bar: null }],
  best: [{ label: `${label} Best`, href: '/a/b', score: '0.1', bar: null }],
});

async function open(data: unknown) {
  vi.stubGlobal('fetch', () => Promise.resolve({ ok: true, json: () => Promise.resolve(data) }));
  render(<ModelsMenu active={false} />);
  fireEvent.keyDown(screen.getByRole('link', { name: /Models/ }), { key: 'ArrowDown' });
  await screen.findByRole('region', { name: 'Model Evaluations' });
}

afterEach(() => vi.unstubAllGlobals());

describe('ModelsMenu', () => {
  it('shows the models at the left, and the model evals by name at the right', async () => {
    await open({
      feeds: {},
      models: [],
      others: [],
      evals: [modelEval('Petri'), modelEval('AgentHarm')],
      evalCount: 2,
    });
    const regions = screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'));
    expect(regions).toEqual(['Models', 'Model Evaluations']);
    const names = screen.getAllByRole('link', { name: /^(Petri|AgentHarm)$/ }).map((a) => a.textContent);
    expect(names).toEqual(['AgentHarm', 'Petri']);
    expect(screen.getByText('Petri Worst')).toBeTruthy();
    expect(screen.getByText('Petri Best')).toBeTruthy();
  });

  it('opens with a response in an older form, with no evals', async () => {
    await open({ models: [] });
    expect(screen.getByText('No results yet.')).toBeTruthy();
  });
});
