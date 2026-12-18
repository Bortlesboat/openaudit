import { describe, expect, it } from 'vitest';
import { isBadActionRequest } from './bad-action-request';

describe('isBadActionRequest', () => {
  it('knows a malformed action body', () => {
    expect(isBadActionRequest(new Error('Invalid reference.'), 'action')).toBe(true);
    expect(isBadActionRequest(new Error('Connection closed.'), 'action')).toBe(true);
  });
  it('leaves other errors alone', () => {
    expect(isBadActionRequest(new Error('Invalid reference.'), 'render')).toBe(false);
    expect(isBadActionRequest(new TypeError("Cannot read properties of undefined (reading 'id')"), 'action')).toBe(
      false,
    );
    expect(isBadActionRequest('Invalid reference.', 'action')).toBe(false);
  });
});
