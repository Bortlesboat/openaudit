'use client';

import { setSubmissionAction } from '@/app/admin/submissions/actions';
import { Button } from '@/components/ui/button';
import { SelectNative } from '@/components/ui/select-native';
import { Textarea } from '@/components/ui/textarea';
import { SUBMISSION_STATUSES, submissionStatus, type SubmissionStatus } from '@/lib/report';
import { useRouter } from 'nextjs-toploader/app';
import { useState, useTransition } from 'react';
import { toast } from 'sonner';

/** Admins only: the status of one submission, the message that its sender sees on the status page
 * and in the email, and the note for admins. `hasEmail`: the sender gave an address. */
export function SubmissionControl({
  id,
  status,
  message,
  note,
  hasEmail,
}: {
  id: string;
  status: SubmissionStatus;
  message: string;
  note: string;
  hasEmail: boolean;
}) {
  const [next, setNext] = useState<SubmissionStatus>(status);
  const [reply, setReply] = useState(message);
  const [text, setText] = useState(note);
  const [pending, start] = useTransition();
  const router = useRouter();
  const changed = next !== status || reply.trim() !== message.trim() || text.trim() !== note.trim();
  const emails = hasEmail && next !== status && submissionStatus(next).email;
  const save = () =>
    start(async () => {
      const result = await setSubmissionAction(id, next, reply, text);
      if (!result.ok) return void toast.error(result.error);
      if (result.emailed === false) toast.error('Saved, but the email to the sender failed.');
      else toast.success(result.emailed ? 'Saved and emailed the sender.' : 'Saved.');
      router.refresh();
    });
  return (
    <div className="flex flex-col gap-2">
      <SelectNative
        aria-label="Status"
        value={next}
        onChange={(e) => setNext(e.target.value as SubmissionStatus)}
        className="h-8 text-xs sm:h-8 sm:text-xs"
      >
        {SUBMISSION_STATUSES.map((s) => (
          <option key={s.id} value={s.id}>
            {s.label}
          </option>
        ))}
      </SelectNative>
      <Textarea
        aria-label="Message to sender"
        value={reply}
        onChange={(e) => setReply(e.target.value)}
        placeholder="Message to the sender (optional)"
        className="min-h-20 text-xs md:text-xs"
      />
      <Textarea
        aria-label="Note for admins"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Note for admins"
        className="min-h-14 text-xs md:text-xs"
      />
      <Button size="sm" className="h-7 self-end text-xs" disabled={!changed || pending} onClick={save}>
        {pending ? 'Saving…' : emails ? 'Save and Email' : 'Save'}
      </Button>
    </div>
  );
}
