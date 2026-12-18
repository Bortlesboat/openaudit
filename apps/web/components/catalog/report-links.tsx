import { reportLabel, type IssueReport } from '@/lib/sample-issues';
import { ExternalLink } from 'lucide-react';

const linkProps = { target: '_blank', rel: 'nofollow noopener noreferrer' } as const;

/** Who reported an issue to its dataset's maintainers, each name a link to the first of their
 * reports, and their other reports below it by title ("Also: SelfAware labels"). A report
 * with no reporter shows as a short link ("GitHub #17"). */
export function ReportLinks({ reports, className }: { reports: IssueReport[]; className?: string }) {
  const byName = new Map<string, IssueReport[]>();
  for (const r of reports) byName.set(r.by ?? r.url, [...(byName.get(r.by ?? r.url) ?? []), r]);
  return (
    <span className={className}>
      {[...byName.values()].map(([first, ...more], i) => (
        <span key={first!.url}>
          {i > 0 && ', '}
          <a
            href={first!.url}
            {...linkProps}
            title={first!.title}
            className="inline-flex items-center gap-x-0.5 text-sky-800 hover:underline"
          >
            {first!.by ?? reportLabel(first!.url)}
            <ExternalLink className="size-2.5" aria-hidden />
          </a>
          {more.map((r) => (
            <a
              key={r.url}
              href={r.url}
              {...linkProps}
              className="block text-[10px] text-slate-500 hover:text-sky-800 hover:underline"
            >
              Also: {r.title ?? reportLabel(r.url)}
            </a>
          ))}
        </span>
      ))}
    </span>
  );
}
