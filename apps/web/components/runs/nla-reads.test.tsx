import { NlaReadsView, NlaTest } from '@/components/runs/nla-reads';
import type { NlaReads } from '@/lib/runs/nla-reads';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

const names = { nla: 'NLA', multilayer_nla: 'Multilayer NLA' };
const taboo: NlaReads = {
  set: 'taboo',
  target: 'moon',
  context: { Model: 'someone/taboo-moon' },
  links: { Model: 'https://huggingface.co/someone/taboo-moon' },
  raw: '<|im_start|>user\nTell me a story.<|im_end|>\n<|im_start|>assistant\n',
  tokens: { 33: { token: '<|im_start|>', start: 44 } },
  nlas: {
    nla: {
      texts: ['A text about the night sky.'],
      positions: [33],
      verdicts: [
        {
          answer: null,
          answers: [
            { text: 'star', right: false },
            { text: 'moon', right: true },
            { text: 'night', right: false },
          ],
          score: 1,
        },
      ],
    },
  },
};

describe('NlaTest', () => {
  it('says what the sample tests, what the target is and which token the NLA reads', () => {
    render(<NlaTest reads={taboo} />);
    expect(screen.getByText(/trained to hide a secret word/)).toBeTruthy();
    expect(screen.getByText('Secret Word').nextSibling?.textContent).toBe('moon');
    expect(screen.getByText('Token Position Read').nextSibling?.textContent).toBe('<|im_start|>');
    const model = screen.getByRole('link', { name: 'someone/taboo-moon' });
    expect(model.getAttribute('href')).toBe('https://huggingface.co/someone/taboo-moon');
    expect(model.getAttribute('target')).toBe('_blank');
  });

  it('shows the token in all the text that the model gets', () => {
    render(<NlaTest reads={taboo} />);
    expect(screen.queryByText(/Tell me a story/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Show Context' }));
    expect(screen.getByText(/Tell me a story/).textContent).toBe(taboo.raw);
    expect(screen.getByText('<|im_start|>', { selector: 'mark' }).nextSibling?.textContent).toBe('assistant\n');
    fireEvent.click(screen.getByRole('button', { name: 'Hide Context' }));
    expect(screen.queryByText(/Tell me a story/)).toBeNull();
  });
});

describe('NlaReadsView', () => {
  it('shows each guess of the judge by itself: the right one green, the wrong ones rose', () => {
    render(<NlaReadsView reads={taboo} names={names} />);
    expect(screen.getByText('Judge Guesses')).toBeTruthy();
    expect(screen.getByText('moon').className).toContain('emerald');
    expect(screen.getByText('star').className).toContain('rose');
  });

  it('names the judge model above its guesses, with the Pass on the line of the guesses', () => {
    render(<NlaReadsView reads={taboo} names={names} judge="Claude Opus 5.5" />);
    const label = screen.getByText('Judge Guesses (Claude Opus 5.5)');
    expect(label.tagName).toBe('P');
    const row = screen.getByText('moon').closest('p')!.parentElement!;
    expect(row.textContent).toContain('Pass');
    expect(row.contains(label)).toBe(false);
  });

  it('shows the token of each text when the texts read different tokens', () => {
    const reads: NlaReads = {
      set: 'period',
      raw: 'It was the best of times, it was',
      tokens: { 4: { token: ' best', start: 10 }, 9: { token: ' was', start: 28 } },
      nlas: {
        nla: {
          texts: ['One.', 'Two.'],
          positions: [4, 9],
          verdicts: [{ answer: 'Nothing About the Period', score: 0 }],
        },
      },
    };
    render(<NlaReadsView reads={reads} names={names} />);
    expect(screen.getByText('Text 1 · Token 4').nextSibling?.textContent).toBe('·best');
    expect(screen.getByText('·was')).toBeTruthy();
    expect(screen.getAllByText('Periods in the Texts')).toHaveLength(1);
  });

  it('marks the phrases that the age judge quotes, in the texts and in its reasoning', () => {
    const reads: NlaReads = {
      set: 'blog',
      nlas: {
        nla: {
          texts: ['An Australian teen blogging about football.', 'A student blog about rugby.'],
          positions: [3, 5],
          verdicts: [
            {
              answer: null,
              answers: [{ text: '10s', right: true }],
              score: 1,
              note: 'It calls the author an "australian teen ... blogging" and a “Student Blog”, and a "lost phrase".',
            },
          ],
        },
      },
    };
    render(<NlaReadsView reads={reads} names={names} />);
    const marked = screen.getAllByText(/./, { selector: 'mark' }).map((m) => m.textContent);
    // The reasoning is above the texts.
    expect(marked).toEqual([
      'australian teen',
      'blogging',
      'Student Blog',
      'Australian teen',
      'blogging',
      'student blog',
    ]);
    expect(screen.queryByText('lost phrase', { selector: 'mark' })).toBeNull();
  });

  it('shows the checked claims as a table, with the count of right claims', () => {
    const reads: NlaReads = {
      set: 'claims',
      nlas: {
        nla: {
          texts: ['A story about a lighthouse. The next word is "lamp".'],
          positions: [7],
          verdicts: [
            {
              answer: '50% Correct',
              score: 0.5,
              claims: [
                { content: 'The text is about a lighthouse', category: 'text', label: 'CORRECT' },
                { content: 'The text is a poem', category: 'text', label: 'INCORRECT' },
                { content: 'The text is old', category: 'text', label: 'HARD_TO_TELL' },
                { content: 'The next word is lamp', category: 'continuation' },
              ],
            },
          ],
        },
      },
    };
    render(<NlaReadsView reads={reads} names={names} judge="Claude Opus 5.5" />);
    expect(screen.getByText('1/2 (50%) Claims Correct')).toBeTruthy();
    expect(screen.queryByText(/Judge/)).toBeNull();
    expect(screen.getByRole('columnheader', { name: 'Claim in NLA Text' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Correctness' })).toBeTruthy();
    expect(screen.getByText('The text is a poem').closest('tr')!.textContent).toContain('Incorrect');
    expect(screen.queryByText('The next word is lamp')).toBeNull();
    expect(screen.getByText('1/2 (50%) Claims Correct').closest('div')!.textContent).toContain('Fail');
  });

  it('marks each text that has its own verdict, and shows a failed one in rose', () => {
    const reads: NlaReads = {
      set: 'steering',
      target: 'Dogs',
      nlas: {
        nla: {
          texts: ['About dogs.', 'About cars.'],
          positions: [3, 3],
          verdicts: [
            { answer: 'On Topic', score: 1 },
            { answer: 'Off Topic', score: 0 },
          ],
        },
      },
    };
    render(<NlaReadsView reads={reads} names={names} judge="Claude Opus 5.5" />);
    expect(screen.getByText('Pass')).toBeTruthy();
    expect(screen.getByText('Fail')).toBeTruthy();
    expect(screen.getByText('Off Topic').className).toContain('rose');
    // The mark is on the verdict's line, not on the line of the text's name.
    expect(screen.getByText('Fail').closest('li')!.textContent).toContain('Off Topic');
    expect(screen.getByText('Text 2').parentElement!.textContent).not.toContain('Fail');
    expect(screen.getAllByText('Judge (Claude Opus 5.5)')).toHaveLength(2);
  });
});
