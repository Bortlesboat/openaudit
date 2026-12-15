import { InfoPopover } from '@/components/info-popover';
import { nearText } from '@/lib/methods';
import { cn } from '@/lib/utils';

/** The asterisk after a name or a place that is within error of others (`near`). It says so on
 * hover or tap. `plain`: text with a title, for a place in a link, a menu or a line
 * that can wrap (a button can wrap to a line of its own). */
export function WithinError({ near, plain, className }: { near?: number[]; plain?: boolean; className?: string }) {
  if (!near?.length) return null;
  const text = nearText(near);
  if (plain)
    return (
      <span title={text} className={cn('text-slate-500', className)}>
        *
      </span>
    );
  return (
    <InfoPopover
      label="Within Error"
      trigger={
        <>
          <span aria-hidden>*</span>
          <span className="sr-only">{text}</span>
        </>
      }
      triggerClassName={cn('relative z-10 px-px text-xs leading-none text-slate-500 no-underline', className)}
      contentClassName="text-xs font-normal"
    >
      {text} The gap is too small to be sure of the order.
    </InfoPopover>
  );
}
