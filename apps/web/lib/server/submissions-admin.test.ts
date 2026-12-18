import { submissionStatusEmail } from '@/lib/email/templates';
import { isSubmissionToken, statusOf } from '@/lib/report';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const findUnique = vi.fn();
const update = vi.fn();
const sendEmail = vi.fn();
vi.mock('@/lib/db', () => ({
  prisma: {
    submission: { findUnique: (...a: unknown[]) => findUnique(...a), update: (...a: unknown[]) => update(...a) },
  },
}));
vi.mock('@/lib/email/send', () => ({ sendEmail: (...a: unknown[]) => sendEmail(...a) }));

const { setSubmissionState, publicSubmission } = await import('./submissions-admin');

const TOKEN = '0123456789abcdef0123456789abcdef';
const row = (r: Record<string, unknown> = {}) => ({
  id: 'id1',
  number: 5,
  token: TOKEN,
  type: 'method',
  status: 'reviewing',
  email: 'a@b.co',
  ...r,
});

describe('statusOf', () => {
  it('reads the old statuses as the new ones', () => {
    expect(statusOf('received')).toBe('reviewing');
    expect(statusOf('declined')).toBe('rejected');
    expect(statusOf('more_info')).toBe('more_info');
  });
});

describe('isSubmissionToken', () => {
  it('takes 32 hex characters only', () => {
    expect(isSubmissionToken(TOKEN)).toBe(true);
    expect(isSubmissionToken('12')).toBe(false);
    expect(isSubmissionToken(TOKEN.toUpperCase())).toBe(false);
  });
});

describe('submissionStatusEmail', () => {
  it('has the status, the escaped message and the link, and no reference', () => {
    const e = submissionStatusEmail({
      label: 'Method',
      status: 'More Information Requested',
      message: 'Send the <recipe>.',
      statusUrl: `https://x.test/submissions/${TOKEN}`,
      moreInfo: true,
    });
    expect(e.subject).toBe('More Information Requested: your OpenAudit submission');
    expect(e.text + e.subject).not.toContain('SUB-');
    expect(e.text).toContain('Send the <recipe>.');
    expect(e.text).toContain('Reply to this email');
    expect(e.html).toContain('Send the &lt;recipe&gt;.');
    expect(e.html).toContain(`/submissions/${TOKEN}`);
  });
});

describe('setSubmissionState', () => {
  beforeEach(() => {
    findUnique.mockReset();
    update.mockReset();
    sendEmail.mockReset();
  });

  it('returns null for an unknown submission', async () => {
    findUnique.mockResolvedValue(null);
    expect(await setSubmissionState('x', { status: 'accepted', message: '', note: '' })).toBeNull();
    expect(update).not.toHaveBeenCalled();
  });

  it('emails the sender when the status changes to one that emails', async () => {
    findUnique.mockResolvedValue(row());
    expect(await setSubmissionState('id1', { status: 'accepted', message: ' Thanks! ', note: '' })).toEqual({
      emailed: true,
    });
    expect(update.mock.calls[0][0].data).toMatchObject({ status: 'accepted', message: 'Thanks!', note: null });
    expect(update.mock.calls[0][0].data.statusAt).toBeInstanceOf(Date);
    expect(sendEmail).toHaveBeenCalledWith('a@b.co', 'submission_status', expect.anything());
    expect(sendEmail.mock.calls[0][2].text).toContain('Thanks!');
  });

  it('does not email for the same status, Under Review, or an anonymous sender', async () => {
    findUnique.mockResolvedValue(row({ status: 'accepted' }));
    expect(await setSubmissionState('id1', { status: 'accepted', message: 'x', note: '' })).toEqual({ emailed: null });
    expect(update.mock.calls[0][0].data.statusAt).toBeUndefined();
    findUnique.mockResolvedValue(row({ status: 'more_info' }));
    expect(await setSubmissionState('id1', { status: 'reviewing', message: '', note: '' })).toEqual({ emailed: null });
    findUnique.mockResolvedValue(row({ email: null }));
    expect(await setSubmissionState('id1', { status: 'rejected', message: '', note: '' })).toEqual({ emailed: null });
    expect(sendEmail).not.toHaveBeenCalled();
  });

  it('saves even when the email fails', async () => {
    findUnique.mockResolvedValue(row({ status: 'received' }));
    sendEmail.mockRejectedValue(new Error('down'));
    vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(await setSubmissionState('id1', { status: 'more_info', message: '', note: '' })).toEqual({ emailed: false });
    expect(update).toHaveBeenCalled();
  });
});

describe('publicSubmission', () => {
  it('selects no text, fields or address', async () => {
    findUnique.mockResolvedValue({ type: 'method', status: 'declined', message: null });
    expect((await publicSubmission(TOKEN))?.status).toBe('rejected');
    const select = findUnique.mock.calls.at(-1)![0].select;
    expect(Object.keys(select).sort()).toEqual(['createdAt', 'message', 'status', 'statusAt', 'type']);
  });
});
