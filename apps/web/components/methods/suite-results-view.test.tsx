import { SuiteResultsView, type SuiteInput } from '@/components/methods/suite-results-view';
import { valueKey, type ArtifactPoint, type EvalView } from '@/lib/methods';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

const view = (slug: string, displayName: string): EvalView => ({
  slug,
  displayName,
  topics: [],
  version: '1',
  links: [],
  suite: { slug: 'bench', displayName: 'Bench' },
  metrics: [
    { key: 'score', displayName: 'Score', aggregation: 'custom', direction: 'higher_is_better', headline: true },
  ],
});
const artifact = (variantId: string, subject: string, one: number, two: number): ArtifactPoint => ({
  id: `${variantId}-${subject}`,
  key: `${variantId}-${subject}`,
  displayName: variantId,
  variantId,
  subject,
  sites: [],
  params: {},
  sourceUrl: null,
  values: { [valueKey('one', 'score')]: one, [valueKey('two', 'score')]: two },
});
const input = (artifacts: ArtifactPoint[]): SuiteInput => ({
  method: { slug: 'tools', compare: { groupBy: [] } },
  variants: [
    { id: 'a', slug: 'alpha', displayName: 'Alpha', baseline: false, access: 'white_box' },
    { id: 'b', slug: 'beta', displayName: 'Beta', baseline: false, access: 'white_box' },
  ],
  params: [],
  evals: [view('one', 'Bench One'), view('two', 'Bench Two')],
  artifacts,
});
const one = [artifact('a', 'org/m', 0.1, 0.2), artifact('b', 'org/m', 0.3, 0.4)];
const names = { 'org/m': 'Model M', 'org/n': 'Model N' };

describe('SuiteResultsView with no matched rule', () => {
  afterEach(cleanup);

  it('shows nothing without `plain`', () => {
    const { container } = render(<SuiteResultsView input={input(one)} names={names} initial={{}} variantRows />);
    expect(container).toBeEmptyDOMElement();
  });

  it('with `plain`, has a row for each variant, a column for each eval, and the model', () => {
    render(<SuiteResultsView input={input(one)} names={names} initial={{}} variantRows plain />);
    expect(screen.getAllByRole('rowheader').map((h) => h.textContent)).toEqual(['🥇Beta', '🥈Alpha']);
    expect(screen.getByRole('link', { name: 'One' })).toHaveAttribute('href', '/evaluations/one');
    expect(screen.getByRole('link', { name: 'Two' })).toBeInTheDocument();
    expect(screen.getByText('Model M')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Model' })).toBeNull();
  });

  it('keeps the places within error, each with an asterisk', () => {
    const noisy = one.map((a) => ({ ...a, errors: Object.fromEntries(Object.keys(a.values).map((k) => [k, 0.2])) }));
    render(<SuiteResultsView input={input(noisy)} names={names} initial={{}} variantRows plain />);
    expect(screen.getAllByRole('rowheader').map((h) => h.textContent)).toEqual(['🥇Beta', '🥈Alpha']);
    expect(screen.getAllByTitle('Rank 1 of 2 (± 0.2)')).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Within error of 2nd place.' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Within error of 1st place.' })).toHaveLength(2);
  });

  it('has a model menu when there are more models', () => {
    const two = [...one, artifact('a', 'org/n', 0.8, 0.9)];
    render(<SuiteResultsView input={input(two)} names={names} initial={{ on: 'n' }} variantRows plain />);
    expect(screen.getByRole('button', { name: 'Model' })).toHaveTextContent('Model N');
    expect(screen.getAllByRole('rowheader')).toHaveLength(1);
  });
});
