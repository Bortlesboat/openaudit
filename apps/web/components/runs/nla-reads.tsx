'use client';

import { Section } from '@/components/catalog/parts';
import { PassMark } from '@/components/runs/pass-mark';
import { tokenText } from '@/lib/runs/lens-readout';
import {
  claimTally,
  judgeQuotes,
  judgedTogether,
  nlaPassed,
  nlaSet,
  oneToken,
  phraseRanges,
  type NlaRead,
  type NlaReads,
  type NlaToken,
  type NlaVerdict,
} from '@/lib/runs/nla-reads';
import { cn } from '@/lib/utils';
import { ChevronRight, ExternalLink } from 'lucide-react';
import { useState, type ReactNode } from 'react';

const CLAIM_LABELS: Record<string, { text: string; className: string }> = {
  CORRECT: { text: 'Correct', className: 'bg-emerald-50 text-emerald-800' },
  INCORRECT: { text: 'Incorrect', className: 'bg-rose-50 text-rose-800' },
  HARD_TO_TELL: { text: 'Hard to Tell', className: 'bg-slate-100 text-slate-600' },
};

/** What the sample tests: the question, the target, the facts about it and the token that the NLAs
 * read. Above the transcript. */
export function NlaTest({ reads }: { reads: NlaReads }) {
  const set = nlaSet(reads);
  const token = oneToken(reads);
  return (
    <Section title="What This Sample Tests" titleClassName="sr-only" className="gap-2">
      {set && <p className="text-sm/5 text-slate-800">{set.test}</p>}
      <dl className="grid grid-cols-1 gap-x-6 gap-y-1.5 text-xs @lg:grid-cols-2 @lg:[&>:nth-child(even)]:justify-self-end">
        {reads.target && <Term label={set?.target ?? 'Target'} text={reads.target} good />}
        {Object.entries(reads.context ?? {}).map(([k, v]) => (
          <Term key={k} label={k} text={v} href={reads.links?.[k]} />
        ))}
      </dl>
      {token && (
        <div className="text-xs">
          <TokenRead at={token} raw={reads.raw} label="Token Position Read" />
        </div>
      )}
    </Section>
  );
}

/** Puts the marked token in the middle of its scroll box. */
function center(el: HTMLElement | null) {
  const box = el?.parentElement;
  if (el && box) box.scrollTop = el.offsetTop - box.clientHeight / 2;
}

/** The token that an NLA reads, with a button that shows it in all the text that the model gets. */
function TokenRead({ at, raw, label }: { at: NlaToken; raw?: string; label: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-slate-500">{label}</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono break-all text-slate-700">
          {tokenText(at.token)}
        </span>
        {raw && (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="flex items-center gap-0.5 rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] font-medium text-sky-800 hover:bg-slate-50"
          >
            {open ? 'Hide Context' : 'Show Context'}
            <ChevronRight className={cn('size-3 transition-transform', open && 'rotate-90')} aria-hidden />
          </button>
        )}
      </div>
      {raw && open && (
        <div className="relative max-h-72 overflow-y-auto rounded-md bg-slate-100 p-2.5 font-mono text-[11px]/4 break-words whitespace-pre-wrap text-slate-700">
          {raw.slice(0, at.start)}
          <mark ref={center} className="rounded bg-violet-200 px-0.5 font-semibold text-violet-950">
            {tokenText(at.token)}
          </mark>
          {at.token.includes('\n') && '\n'}
          {raw.slice(at.start + at.token.length)}
        </div>
      )}
    </div>
  );
}

/**
 * What each NLA wrote about one sample, and the judge's verdict on it. `names`: the display name of
 * each NLA key, in the order to show them. `judge`: the judge model's name, when the sample keeps it.
 */
export function NlaReadsView({
  reads,
  names,
  judge,
}: {
  reads: NlaReads;
  names: Record<string, string>;
  judge?: string;
}) {
  const keys = [...new Set([...Object.keys(names), ...Object.keys(reads.nlas)])].filter((k) => reads.nlas[k]);
  const together = keys.some((k) => judgedTogether(reads.nlas[k]!));
  return (
    <Section
      title="NLA Texts"
      info={
        <>
          For each text, the NLA reads the model&apos;s activations at one token. It does not see the prompt.{' '}
          {together
            ? 'A judge reads all texts of one NLA and gives one verdict.'
            : 'A judge reads each text and gives a verdict.'}
        </>
      }
    >
      <div className={cn('grid grid-cols-1 gap-4', keys.length > 1 && '@2xl:grid-cols-2')}>
        {keys.map((k) => (
          <Nla key={k} name={names[k] ?? k} read={reads.nlas[k]!} reads={reads} judgeModel={judge} />
        ))}
      </div>
    </Section>
  );
}

function Term({ label, text, href, good }: { label: string; text: string; href?: string; good?: boolean }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1.5">
      <dt className="shrink-0 text-slate-500">{label}</dt>
      <dd
        className={cn(
          'min-w-0 rounded px-1.5 py-0.5 break-words',
          good ? 'bg-emerald-50 text-emerald-900' : 'bg-slate-100 text-slate-700',
        )}
      >
        {href?.startsWith('https://') ? (
          <a href={href} target="_blank" rel="noopener noreferrer" className="text-sky-800 hover:underline">
            {text}
            <ExternalLink className="mb-0.5 ml-1 inline size-3" aria-hidden />
          </a>
        ) : (
          text
        )}
      </dd>
    </div>
  );
}

function Nla({ name, read, reads, judgeModel }: { name: string; read: NlaRead; reads: NlaReads; judgeModel?: string }) {
  // A set's own label ("Ages in the Texts") as it is; the plain one names the judge model, and so do
  // the guesses of the secret word.
  const judge =
    reads.set === 'taboo' && judgeModel
      ? `Judge Guesses (${judgeModel})`
      : (nlaSet(reads)?.judge ?? (judgeModel ? `Judge (${judgeModel})` : undefined));
  const { texts, positions, verdicts } = read;
  const together = judgedTogether(read);
  const many = new Set(positions).size > 1;
  // The phrases that the age and period judges quote, to mark in the texts and in the reasoning.
  const quotesOf = (i: number) =>
    GROUPS.has(reads.set) ? judgeQuotes((together ? verdicts[0] : verdicts[i])?.note) : [];
  const inTexts = (quotes: string[]) => quotes.filter((q) => texts.some((t) => phraseRanges(t, [q]).length));
  return (
    <section aria-label={name} className="flex min-w-0 flex-col gap-2">
      <h3 className="text-xs font-semibold text-slate-700">{name}</h3>
      {together && <Verdict verdict={verdicts[0]!} label={judge} set={reads.set} marks={inTexts(quotesOf(0))} />}
      <ol className="flex flex-col gap-2">
        {texts.map((text, i) => {
          const at = many ? reads.tokens?.[positions[i]!] : undefined;
          const label = `Text ${i + 1}${many ? ` · Token ${positions[i]}` : ''}`;
          return (
            <li key={i} className="flex flex-col gap-1.5 rounded-md border border-slate-200 bg-white p-2.5">
              {texts.length > 1 && (
                <div className="flex items-baseline justify-between gap-2 text-[11px] text-slate-500 tabular-nums">
                  <span className="min-w-0">{at ? <TokenRead at={at} raw={reads.raw} label={label} /> : label}</span>
                </div>
              )}
              <p className="text-xs/5 break-words whitespace-pre-line text-slate-800">
                {text.trim() ? (
                  <Marked text={text} phrases={quotesOf(i)} />
                ) : (
                  <span className="text-slate-400">The NLA wrote no text.</span>
                )}
              </p>
              {!together && verdicts[i] && (
                <>
                  <hr className="mx-6 my-1.5 border-slate-200" />
                  <Verdict
                    verdict={verdicts[i]}
                    label={judge}
                    set={reads.set}
                    marks={inTexts(quotesOf(i)).filter((q) => phraseRanges(text, [q]).length)}
                    passed={nlaPassed(verdicts[i].score)}
                  />
                </>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

const CHIP = 'rounded px-1.5 py-0.5 break-words';
const GOOD = 'bg-emerald-50 text-emerald-900';
const BAD = 'bg-rose-50 text-rose-800';
const PLAIN = 'bg-slate-100 text-slate-700';

/** A verdict's color: green when it passes, rose when it fails. */
const verdictColor = (v: NlaVerdict) =>
  nlaPassed(v.score) === true ? GOOD : nlaPassed(v.score) === false ? BAD : PLAIN;

/** Sets whose judge lists claims about the age or the period. */
const GROUPS = new Set(['blog', 'period']);
/** Sets whose wrong answers are rose: the claims with the wrong group, and the wrong guesses. */
const WRONG_ROSE = new Set([...GROUPS, 'taboo']);
/** Sets whose label is on a line of its own, above the answers. */
const STACKED = new Set(['taboo']);

/** `text` with each of `phrases` marked in amber. */
function Marked({ text, phrases }: { text: string; phrases: string[] }) {
  const ranges = phrases.length ? phraseRanges(text, phrases) : [];
  if (!ranges.length) return <>{text}</>;
  const parts: ReactNode[] = [];
  let at = 0;
  for (const [start, end] of ranges) {
    parts.push(text.slice(at, start));
    parts.push(
      <mark key={start} className="rounded-sm bg-amber-100 text-inherit">
        {text.slice(start, end)}
      </mark>,
    );
    at = end;
  }
  parts.push(text.slice(at));
  return <>{parts}</>;
}

/** `marks`: phrases the judge quotes that the texts have, marked in its reasoning. `passed`: the
 * text's Pass or Fail, on the right of the answers. */
function Verdict({
  verdict: v,
  label = 'Judge',
  set,
  marks = [],
  passed = null,
}: {
  verdict: NlaVerdict;
  label?: string;
  set: string;
  marks?: string[];
  passed?: boolean | null;
}) {
  const wrong = WRONG_ROSE.has(set) ? BAD : PLAIN;
  const stacked = STACKED.has(set);
  if (v.claims) return <ClaimsVerdict verdict={v} passed={passed} />;
  return (
    <div className="flex flex-col gap-1 text-xs text-slate-600">
      {stacked && <p className="text-slate-500">{label}</p>}
      <div className="flex items-start justify-between gap-3">
        <p className="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-1">
          {!stacked && <span className="text-slate-500">{label}</span>}
          {v.answers?.length ? (
            v.answers.map((a, i) => (
              <span key={i} className={cn(CHIP, a.right ? GOOD : wrong)}>
                {a.text}
              </span>
            ))
          ) : (
            <span className={cn(CHIP, verdictColor(v))}>{v.answer ?? 'No Verdict'}</span>
          )}
          {v.note && (
            <span className="min-w-0 break-words">
              <Marked text={v.note} phrases={marks} />
            </span>
          )}
        </p>
        {passed !== null && (
          <span className="shrink-0">
            <PassMark attempt={{ status: 'success', passed }} label />
          </span>
        )}
      </div>
    </div>
  );
}

const HEAD = 'pb-1 text-left text-[10px] font-medium tracking-wide text-slate-400 uppercase';

/** The claims verdict: how many of the claims that the judge checked against the text are right, and
 * each of them. Claims about later text or about the model itself are not checked, so it leaves them
 * out. */
function ClaimsVerdict({ verdict: v, passed }: { verdict: NlaVerdict; passed: boolean | null }) {
  const { checked, right, judged } = claimTally(v.claims ?? []);
  const answer = judged
    ? `${right}/${judged} (${Math.round((100 * right) / judged)}%) Claims Correct`
    : 'No Claim to Check';
  return (
    <div className="flex flex-col gap-1 text-xs text-slate-600">
      <div className="flex items-start justify-between gap-3">
        <p>
          <span className={cn(CHIP, verdictColor(v))}>{answer}</span>
        </p>
        {passed !== null && (
          <span className="shrink-0">
            <PassMark attempt={{ status: 'success', passed }} label />
          </span>
        )}
      </div>
      {checked.length > 0 && (
        <table className="mt-2 w-full border-collapse">
          <thead>
            <tr>
              <th scope="col" className={cn(HEAD, 'pr-3')}>
                Claim in NLA Text
              </th>
              <th scope="col" className={HEAD}>
                Correctness
              </th>
            </tr>
          </thead>
          <tbody>
            {checked.map((c, i) => {
              const label = CLAIM_LABELS[c.label!];
              return (
                <tr key={i} className="align-baseline">
                  <td className="py-0.5 pr-3 break-words">{c.content}</td>
                  <td className="py-0.5">
                    <span
                      className={cn(
                        'inline-block rounded px-1.5 py-0.5 text-[11px] whitespace-nowrap',
                        label?.className ?? 'bg-slate-100 text-slate-600',
                      )}
                    >
                      {label?.text ?? c.label}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
