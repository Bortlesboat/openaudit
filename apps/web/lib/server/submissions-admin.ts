import { prisma } from '@/lib/db';
import { sendEmail } from '@/lib/email/send';
import { submissionStatusEmail } from '@/lib/email/templates';
import { NEXT_PUBLIC_URL } from '@/lib/env';
import {
  reportLabel,
  statusOf,
  statusPath,
  SUBMISSION_STATUSES,
  submissionStatus,
  type ReportType,
  type SubmissionStatus,
} from '@/lib/report';

// The admin list of submissions from the navbar's Submit form, and its status changes.

const LIST_LIMIT = 300;

/** The statuses that a status filter shows: the old values go with their new ones. */
const STORED: Record<SubmissionStatus, string[]> = {
  reviewing: ['reviewing', 'received'],
  more_info: ['more_info'],
  accepted: ['accepted'],
  rejected: ['rejected', 'declined'],
};

/** The newest submissions, with one status or all. */
export async function adminSubmissions(status: SubmissionStatus | null) {
  const where = status ? { status: { in: STORED[status] } } : {};
  const [rows, counts] = await Promise.all([
    prisma.submission.findMany({ where, orderBy: { createdAt: 'desc' }, take: LIST_LIMIT }),
    prisma.submission.groupBy({ by: ['status'], _count: { _all: true } }),
  ]);
  const byStatus = Object.fromEntries(SUBMISSION_STATUSES.map((s) => [s.id, 0])) as Record<SubmissionStatus, number>;
  for (const c of counts) byStatus[statusOf(c.status)] += c._count._all;
  return {
    byStatus,
    rows: rows.map((r) => ({ ...r, status: statusOf(r.status), fields: (r.fields ?? {}) as Record<string, string> })),
  };
}

export type SubmissionUpdate = { status: SubmissionStatus; message: string; note: string };

/** Sets the status, the message to the sender and the admin note. A change to a status that emails
 * (`SUBMISSION_STATUSES[].email`) emails the sender, if they gave an address. `emailed`: that email
 * went; null when none was due. Null when there is no such submission. */
export async function setSubmissionState(
  id: string,
  { status, message, note }: SubmissionUpdate,
): Promise<{ emailed: boolean | null } | null> {
  const row = await prisma.submission.findUnique({ where: { id } });
  if (!row) return null;
  const changed = statusOf(row.status) !== status;
  await prisma.submission.update({
    where: { id },
    data: {
      status,
      message: message.trim() || null,
      note: note.trim() || null,
      ...(changed ? { statusAt: new Date() } : {}),
    },
  });
  const s = submissionStatus(status);
  if (!changed || !s.email || !row.email) return { emailed: null };
  try {
    await sendEmail(
      row.email,
      'submission_status',
      submissionStatusEmail({
        label: reportLabel(row.type as ReportType),
        status: s.label,
        message: message.trim(),
        statusUrl: `${NEXT_PUBLIC_URL}${statusPath(row.token)}`,
        moreInfo: status === 'more_info',
      }),
    );
    return { emailed: true };
  } catch (e) {
    console.error('[submissions] status email failed', e);
    return { emailed: false };
  }
}

/** The sender's view of a submission, by its status page token: no text, fields or address, so
 * that the page cannot show text that someone else wrote to the owner of an address. */
export async function publicSubmission(token: string) {
  const row = await prisma.submission.findUnique({
    where: { token },
    select: { type: true, status: true, message: true, createdAt: true, statusAt: true },
  });
  if (!row) return null;
  return { ...row, type: row.type as ReportType, status: statusOf(row.status) };
}
