import { LocalTime } from '@/components/local-time';
import { Eyebrow, Page, PageTitle } from '@/components/page';
import { SUPPORT_EMAIL } from '@/lib/env';
import { isSubmissionToken, REPLY_TIME, reportLabel, submissionStatus } from '@/lib/report';
import { publicSubmission } from '@/lib/server/submissions-admin';
import { cn } from '@/lib/utils';
import type { Metadata } from 'next';
import { notFound } from 'next/navigation';

export const dynamic = 'force-dynamic';

// The page must not leak its link: no index, and no referrer to the sites that it links to.
export const metadata: Metadata = {
  title: 'Submission Status',
  robots: { index: false, follow: false },
  referrer: 'no-referrer',
};

const TONES = {
  slate: 'bg-slate-100 text-slate-700',
  amber: 'bg-amber-100 text-amber-800',
  emerald: 'bg-emerald-100 text-emerald-800',
  rose: 'bg-rose-100 text-rose-800',
} as const;

/** The status page of one submission, for its sender. The link's random token is the only key, so
 * it shows no text, fields or address from the submission. It does not show the sequential
 * reference either, which would tell how many submissions there are. */
export default async function SubmissionStatusPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const row = isSubmissionToken(token) ? await publicSubmission(token) : null;
  if (!row) notFound();
  const status = submissionStatus(row.status);
  const updated = row.statusAt.getTime() - row.createdAt.getTime() > 60_000;
  return (
    <Page width="narrow" className="mx-auto gap-y-4">
      <div>
        <Eyebrow>Submission Status</Eyebrow>
        <PageTitle>{reportLabel(row.type)} Submission</PageTitle>
        <p className="mt-1 text-xs text-slate-500">
          Submitted <LocalTime value={row.createdAt} mode="date" />
          {updated && (
            <>
              {' · '}Updated <LocalTime value={row.statusAt} mode="date" />
            </>
          )}
        </p>
      </div>
      <span className={cn('w-fit rounded-full px-3 py-1 text-sm font-semibold whitespace-nowrap', TONES[status.tone])}>
        {status.label}
      </span>
      {row.message && (
        <p className="rounded-md bg-slate-100 p-3 text-sm break-words whitespace-pre-wrap text-slate-800">
          {row.message}
        </p>
      )}
      {row.status === 'reviewing' && (
        <p className="text-xs text-slate-500">
          We review submissions in {REPLY_TIME}, depending on our backlog. Keep this link to check its status.
        </p>
      )}
      {row.status === 'more_info' && (
        <p className="text-xs text-slate-500">
          Reply to our email with the information, or write to{' '}
          <a href={`mailto:${SUPPORT_EMAIL}`} className="text-sky-800 hover:underline">
            {SUPPORT_EMAIL}
          </a>{' '}
          with the link to this page.
        </p>
      )}
    </Page>
  );
}
