'use client';

import { setSiteEventHiddenAction } from '@/app/admin/updates/actions';
import { Button } from '@/components/ui/button';
import { SITE_EVENT_LABELS, type SiteEventKind } from '@/lib/site-events';
import { cn } from '@/lib/utils';
import { useRouter } from 'nextjs-toploader/app';
import { useTransition } from 'react';
import { toast } from 'sonner';

export type AdminSiteEvent = {
  id: string;
  kind: string;
  date: string;
  title: string;
  evalVersion: string | null;
  hidden: boolean;
};

/** Admins only. The home page's Latest Updates, newest first, hidden ones too, each with a button
 * that hides it from the feed or shows it again. */
export function SiteEventsTable({ events }: { events: AdminSiteEvent[] }) {
  const [pending, start] = useTransition();
  const router = useRouter();
  const toggle = (e: AdminSiteEvent) =>
    start(async () => {
      const r = await setSiteEventHiddenAction(e.id, !e.hidden);
      if (!r.ok) toast.error(r.error);
      router.refresh();
    });
  if (!events.length) return <p className="text-sm text-slate-500">No updates yet.</p>;
  return (
    <div className="max-h-[32rem] overflow-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm">
        <thead className="sticky top-0 bg-white text-xs text-slate-500">
          <tr>
            <th className="px-3 py-1.5 font-medium">Day</th>
            <th className="px-3 py-1.5 font-medium">Kind</th>
            <th className="px-3 py-1.5 font-medium">Item</th>
            <th className="px-3 py-1.5" />
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} className={cn('border-t border-slate-100', e.hidden && 'text-slate-400')}>
              <td className="px-3 py-1 whitespace-nowrap tabular-nums">{e.date}</td>
              <td className="px-3 py-1 whitespace-nowrap">{SITE_EVENT_LABELS[e.kind as SiteEventKind] ?? e.kind}</td>
              <td className="px-3 py-1">
                {e.title}
                {e.evalVersion && <span className="ml-1.5 font-mono text-xs text-slate-400">{e.evalVersion}</span>}
              </td>
              <td className="px-3 py-1 text-right">
                <Button size="sm" variant="outline" disabled={pending} onClick={() => toggle(e)}>
                  {e.hidden ? 'Show' : 'Hide'}
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
