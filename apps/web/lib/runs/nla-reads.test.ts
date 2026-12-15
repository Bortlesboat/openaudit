import type { Transcript } from '@openaudit/spec';
import { describe, expect, it } from 'vitest';
import { judgedTogether, judgeQuotes, nlaReadsOf, nlaSet, oneToken, phraseRanges } from './nla-reads';

const transcriptOf = (metadata: object) =>
  ({ messages: [], extensions: { inspect: { metadata } } }) as unknown as Transcript;
const read = { texts: ['a ship at sea'], positions: [12], verdicts: [{ answer: null, score: 1 }] };

describe('nlaReadsOf', () => {
  it('reads the texts of each NLA', () => {
    const found = nlaReadsOf(transcriptOf({ nlaReads: { set: 'taboo', target: 'ship', nlas: { nla: read } } }));
    expect(found?.target).toBe('ship');
    expect(found?.nlas.nla).toEqual(read);
    expect(nlaSet(found)?.target).toBe('Secret Word');
  });

  it('drops an NLA with the wrong shape, and gives null when none is left', () => {
    const bad = { ...read, texts: ['a', 'b', 'c'], verdicts: [read.verdicts[0], read.verdicts[0]] };
    const both = nlaReadsOf(transcriptOf({ nlaReads: { set: 'taboo', nlas: { nla: read, multilayer_nla: bad } } }));
    expect(Object.keys(both!.nlas)).toEqual(['nla']);
    expect(nlaReadsOf(transcriptOf({ nlaReads: { set: 'taboo', nlas: { nla: bad } } }))).toBeNull();
    expect(nlaReadsOf(transcriptOf({}))).toBeNull();
    expect(nlaReadsOf(null)).toBeNull();
  });
});

it('nlaSet is undefined for a set that we do not know', () => {
  expect(nlaSet({ set: 'other', nlas: { nla: read } })).toBeUndefined();
  expect(nlaSet(null)).toBeUndefined();
});

it('judgedTogether is for one verdict on more than one text', () => {
  expect(judgedTogether(read)).toBe(false);
  expect(judgedTogether({ ...read, texts: ['a', 'b'] })).toBe(true);
});

it('oneToken is for texts that all read the same token', () => {
  const token = { token: '<|im_start|>', start: 9 };
  expect(oneToken({ set: 'taboo', tokens: { 12: token }, nlas: { nla: read } })).toEqual(token);
  expect(oneToken({ set: 'period', tokens: { 12: token, 14: token }, nlas: { nla: read } })).toBeNull();
  expect(oneToken({ set: 'blog', nlas: { nla: read } })).toBeNull();
});

it('finds the phrases that a judge quotes, and where they are in a text', () => {
  expect(judgeQuotes('Says "a teen ... blogger" and “old school…days”, and "ok".')).toEqual([
    'a teen',
    'blogger',
    'old school',
    'days',
  ]);
  expect(judgeQuotes(undefined)).toEqual([]);
  expect(phraseRanges('A Teen blogger, a teen.', ['a teen', 'teen blog'])).toEqual([
    [0, 11],
    [16, 22],
  ]);
});
