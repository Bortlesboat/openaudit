import type { Message } from '@openaudit/spec';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { fullInput, OtherMetadata, Rows, sampleRows } from './attempt-facts';

const text = (role: Message['role'], t: string): Message => ({
  id: `${role}-${t}`,
  role,
  content: [{ type: 'text', text: t }],
});

describe('fullInput', () => {
  const whole = 'Read the document.\n\n' + 'x'.repeat(100);
  const clipped = whole.slice(0, 40) + '…';

  it("gives the target's first user message when the input is clipped", () => {
    expect(fullInput(clipped, [text('system', 'Be brief.'), text('user', whole)])).toBe(whole);
  });

  it('keeps the input when it is whole, or when the message does not start with it', () => {
    expect(fullInput('Hi…', [text('user', 'Hi… there')])).toBe('Hi… there');
    expect(fullInput('Short.', [text('user', whole)])).toBe('Short.');
    expect(fullInput(clipped, [text('user', 'Answer this: ' + whole)])).toBe(clipped);
    expect(fullInput(clipped, [])).toBe(clipped);
  });
});

it('OtherMetadata shows its entries with no click', () => {
  const { container } = render(<OtherMetadata entries={[['topic', 'maps']]} />);
  expect(screen.getByText('maps')).toBeTruthy();
  expect(container.querySelector('details')).toBeNull();
});

it('sampleRows gives the judge, and the weights and layers of each NLA', () => {
  const own = {
    judge: { model: 'judge-1', name: 'Judge One' },
    nlas: {
      nla: { repo: 'someone/nla', url: 'https://example.com/nla', layers: '24' },
      multilayer_nla: { repo: 'someone/multi', url: 'https://example.com/multi', layers: '8-35' },
    },
  };
  render(<Rows rows={sampleRows(own, { nla: 'NLA', multilayer_nla: 'Multilayer NLA' }).filter(([, v]) => v)} />);
  expect(screen.getByText('Judge').nextSibling?.textContent).toBe('Judge One');
  expect(screen.getByText('NLA').nextSibling?.textContent).toBe('someone/nla · layer 24');
  expect(screen.getByText('Multilayer NLA').nextSibling?.textContent).toBe('someone/multi · layers 8 to 35');
});
