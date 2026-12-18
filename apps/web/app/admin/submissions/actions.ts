'use server';

import { isSubmissionStatus, MESSAGE_LIMIT } from '@/lib/report';
import { setSubmissionState } from '@/lib/server/submissions-admin';
import { getViewer, isAdmin } from '@/lib/server/viewer';
import { revalidatePath } from 'next/cache';

/** `emailed`: the status change emailed the sender (false: the email failed); null when none was due. */
export type SubmissionResult = { ok: true; emailed: boolean | null } | { ok: false; error: string };

/** Admins only: sets a submission's status, its message to the sender and the admin note. */
export async function setSubmissionAction(
  id: string,
  status: string,
  message: string,
  note: string,
): Promise<SubmissionResult> {
  if (!isAdmin(await getViewer())) return { ok: false, error: 'Only admins can do this.' };
  if (!isSubmissionStatus(status)) return { ok: false, error: 'Unknown status.' };
  if (message.length > MESSAGE_LIMIT)
    return { ok: false, error: `The message has more than ${MESSAGE_LIMIT} characters.` };
  if (note.length > MESSAGE_LIMIT) return { ok: false, error: `The note has more than ${MESSAGE_LIMIT} characters.` };
  const done = await setSubmissionState(id, { status, message, note });
  if (!done) return { ok: false, error: 'No such submission.' };
  revalidatePath('/admin', 'layout');
  return { ok: true, emailed: done.emailed };
}
