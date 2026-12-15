import type { Message } from '@openaudit/spec';
import { describe, expect, it } from 'vitest';
import { CANARY, NO_TRAINING } from './legal';
import { DEFAULT_NLA, nlaComment, nlaFor, nlaProps, nlaSources } from './nla';

const msg = (role: Message['role'], text: string): Message => ({ id: role, role, content: [{ type: 'text', text }] });

describe('nlaProps', () => {
  it('keeps user and assistant messages in turn', () => {
    expect(nlaProps([msg('user', 'Hi'), msg('assistant', 'Hello')])).toEqual({
      messages: [
        { role: 'user', content: 'Hi' },
        { role: 'assistant', content: 'Hello' },
      ],
      refusal: null,
      notes: [],
    });
  });

  it('puts the system prompt in the first user message, with a note', () => {
    const { messages, notes } = nlaProps([msg('system', 'Be kind.'), msg('user', 'Hi'), msg('assistant', 'Hello')]);
    expect(messages[0]).toEqual({ role: 'user', content: 'Be kind.\n\nHi' });
    expect(notes).toEqual(['The system prompt goes in the first user message.']);
  });

  it('joins messages in a row from one role', () => {
    const { messages } = nlaProps([msg('user', 'a'), msg('assistant', 'b'), msg('assistant', 'c')]);
    expect(messages[1]).toEqual({ role: 'assistant', content: 'b\n\nc' });
  });

  it('leaves out thinking, with a note', () => {
    const reply: Message = {
      id: 'reply',
      role: 'assistant',
      content: [
        { type: 'reasoning', kind: 'raw', text: 'secret' },
        { type: 'text', text: 'Hello' },
      ],
    };
    const { messages, notes } = nlaProps([msg('user', 'Hi'), reply]);
    expect(messages[1].content).toBe('Hello');
    expect(notes).toEqual(['Sends the transcript without thinking.']);
  });

  it.each<[string, Message[], RegExp]>([
    ['no messages', [], /no messages/],
    ['a reply first', [msg('assistant', 'Hello')], /starts with a user message/],
    ['tool calls', [msg('user', 'Hi'), msg('tool', '4')], /tool calls/],
    ['too much text', [msg('user', 'x'.repeat(16385))], /16,384-character limit \(it has 16,385\)/],
  ])('refuses %s, and gives no messages', (_, thread, refusal) => {
    const nla = nlaProps(thread);
    expect(nla.refusal).toMatch(refusal);
    expect(nla.messages).toEqual([]);
  });
});

describe('nlaFor', () => {
  const sources = nlaSources(
    {
      sources: [
        { modelId: 'llama', id: 'l53', model: { displayName: 'Llama' } },
        { modelId: DEFAULT_NLA.modelId, id: DEFAULT_NLA.id },
      ],
    },
    [{ id: 'llama', hfRepoId: 'meta-llama/Llama-3.3-70B-Instruct' }],
  );

  it('finds the NLA of the model that wrote the transcript, without case', () => {
    expect(nlaFor(['x', 'meta-llama/llama-3.3-70b-instruct'], sources)).toMatchObject({
      source: { modelId: 'llama', id: 'l53', label: 'Llama' },
      same: true,
    });
  });

  it('falls back to the default NLA, then to any NLA', () => {
    expect(nlaFor(['openai/gpt-5'], sources)).toMatchObject({ source: { id: DEFAULT_NLA.id }, same: false });
    expect(nlaFor(['openai/gpt-5'], sources.slice(0, 1))).toMatchObject({ source: { id: 'l53' }, same: false });
    expect(nlaFor([''], sources).same).toBe(false);
  });
});

describe('nlaComment', () => {
  const source = { evalName: 'Eval', sample: 'sample 1', modelName: 'Model A', url: 'https://openaudit.test/1' };
  const tail = `  \n${NO_TRAINING}  \n${CANARY}`;

  it('gives the sample and the request not to train on it', () => {
    expect(nlaComment({ ...source, nla: DEFAULT_NLA, same: true })).toBe(
      `OpenAudit: Eval sample 1 on Model A. https://openaudit.test/1${tail}`,
    );
  });

  it('warns about another model, and keeps the end when it is too long', () => {
    expect(nlaComment({ ...source, nla: DEFAULT_NLA, same: false })).toMatch(
      /\*\*Warning:\*\* Model A wrote this transcript, but this NLA reads Gemma-3-27B-IT\./,
    );
    const long = nlaComment({ ...source, evalName: 'x'.repeat(600), nla: DEFAULT_NLA, same: false });
    expect(long).toHaveLength(512);
    expect(long.endsWith(tail)).toBe(true);
  });
});
