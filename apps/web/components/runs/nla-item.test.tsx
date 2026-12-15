import { DropdownMenu, DropdownMenuContent } from '@/components/ui/dropdown-menu';
import { loadNlaSources, resetJlensModels } from '@/lib/jlens-models';
import type { NlaOption } from '@/lib/nla';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NlaItem } from './nla-item';

const nla: NlaOption = { messages: [{ role: 'user', content: 'Hi' }], refusal: null, notes: [] };
const LLAMA = ['meta-llama/Llama-3.3-70B-Instruct'];
const replies: Record<string, unknown> = {
  '/api/global': { models: [{ id: 'llama3.3-70b-it', hfRepoId: LLAMA[0] }] },
  '/api/nla/sources': {
    sources: [
      { modelId: 'gemma-3-27b-it', id: 'kitft-l41', model: { displayName: 'Gemma-3-27B-IT' } },
      { modelId: 'llama3.3-70b-it', id: 'kitft-l53', model: { displayName: 'Llama3.3-70B-IT' } },
    ],
  },
};
const source = { evalName: 'Eval', sample: 'sample 1', modelName: 'Model A', url: 'https://openaudit.test/1' };
let submits: { action: string; share: Record<string, unknown> }[] = [];
let tab: { document: Document; opener: unknown } | null;

beforeEach(() => {
  resetJlensModels();
  submits = [];
  vi.stubGlobal('fetch', async (url: string) => new Response(JSON.stringify(replies[new URL(url).pathname])));
  const doc = document.implementation.createHTMLDocument('');
  Object.assign(doc, { write: vi.fn(), close: vi.fn() });
  tab = { document: doc, opener: window };
  vi.stubGlobal('open', () => tab);
  // jsdom does not navigate.
  vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(function (this: HTMLFormElement) {
    submits.push({ action: this.action, share: JSON.parse(String(new FormData(this).get('share'))) });
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

async function show(names: string[], option = nla) {
  render(
    <DropdownMenu open modal={false}>
      <DropdownMenuContent>
        <NlaItem names={names} source={source} nla={option} />
      </DropdownMenuContent>
    </DropdownMenu>,
  );
  await act(async () => void (await loadNlaSources()));
  return screen.getByRole('menuitem');
}

describe('NlaItem', () => {
  it('posts the share from a new tab to the NLA of the model that wrote the transcript', async () => {
    const item = await show(LLAMA);
    expect(item.textContent).toBe('Open in NLA');
    fireEvent.click(item);
    expect(tab!.document.write).toHaveBeenCalledWith(expect.stringContaining('Opening NLA on Llama3.3-70B-IT&hellip;'));
    expect(tab!.opener).toBeNull();
    expect(submits).toEqual([
      {
        action: 'https://www.neuronpedia.org/api/nla/share',
        share: {
          modelId: 'llama3.3-70b-it',
          nlaSourceId: 'kitft-l53',
          messages: nla.messages,
          comment: expect.not.stringContaining('Warning'),
        },
      },
    ]);
  });

  it('opens a model with no NLA on Gemma 3 27B, with a note and a warning in the share', async () => {
    const item = await show(['openai/gpt-5']);
    expect(item.textContent).toBe('Open in NLA (Gemma-3-27B-IT)');
    expect(screen.getByText('Neuronpedia has no NLA for Model A. It opens on Gemma-3-27B-IT.')).toBeTruthy();
    fireEvent.click(item);
    expect(submits[0].share).toMatchObject({
      modelId: 'gemma-3-27b-it',
      nlaSourceId: 'kitft-l41',
      comment: expect.stringContaining('**Warning:** Model A wrote this transcript'),
    });
  });

  it('sends nothing and says so when the browser blocks the tab', async () => {
    tab = null;
    fireEvent.click(await show(LLAMA));
    expect(screen.getByText('The browser blocked the new tab.')).toBeTruthy();
    expect(submits).toEqual([]);
  });

  it('disables the item and shows the refusal', async () => {
    const item = await show(LLAMA, { messages: [], refusal: 'Too long.', notes: [] });
    expect(item.getAttribute('aria-disabled')).toBe('true');
    expect(screen.getByText('Too long.')).toBeTruthy();
  });

  it('shows how the messages differ from the transcript', async () => {
    await show(LLAMA, { ...nla, notes: ['Sends the transcript without thinking.'] });
    expect(screen.getByText('Sends the transcript without thinking.')).toBeTruthy();
  });
});
