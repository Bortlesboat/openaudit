import { describe, expect, it } from 'vitest';
import { creditsOf, issueLabel, reportLabel, reportsOf } from './sample-issues';

describe('sample issue helpers', () => {
  it('keeps credits with a name and reports with an http link', () => {
    expect(creditsOf([{ name: ' Jane ' }, { name: '' }, { url: 'x' }])).toEqual([{ name: 'Jane' }]);
    expect(reportsOf([{ url: 'https://x.org/1', title: 'T' }, { url: 'javascript:alert(1)' }, null])).toEqual([
      { url: 'https://x.org/1', title: 'T' },
    ]);
  });

  it('names a report by its host and number', () => {
    expect(reportLabel('https://github.com/o/r/issues/17')).toBe('GitHub #17');
    expect(reportLabel('https://huggingface.co/datasets/o/d/discussions/3')).toBe('Hugging Face #3');
    expect(reportLabel('https://example.org/report')).toBe('example.org');
  });

  it('labels a note-only issue as such', () => {
    expect(issueLabel({ kind: 'other', effect: 'note' })).toBe('Note only');
    expect(issueLabel({ kind: 'label_error', effect: 'exclude' })).toBe('Label error');
  });
});
