// Known errors in eval samples (EVAL_KNOWN_ERRORS.md). Safe in server and client code.

import type { Credit } from '@openaudit/spec';

export const ISSUE_KINDS = {
  label_error: 'Label error',
  missing_context: 'Missing context',
  prompt_conflict: 'Prompt conflict',
  grader_error: 'Grader error',
  other: 'Other',
} as const;
export type IssueKind = keyof typeof ISSUE_KINDS;
export type IssueStatus = 'proposed' | 'confirmed' | 'rejected';

export const kindLabel = (kind: string) => ISSUE_KINDS[kind as IssueKind] ?? kind;

/** What the public sees for an issue: "Note only" when it changes no pass rate, else its kind. */
export const issueLabel = (i: { kind: string; effect: string }) =>
  i.effect === 'note' ? 'Note only' : kindLabel(i.kind);

/** A report to the dataset maintainers, and who posted it. */
export type IssueReport = { url: string; title?: string; by?: string };

/** The reports of an issue's `reports` JSON: each entry with an http(s) link. */
export function reportsOf(json: unknown): IssueReport[] {
  if (!Array.isArray(json)) return [];
  return json.flatMap((r: { url?: unknown; title?: unknown; by?: unknown }) =>
    typeof r?.url === 'string' && /^https?:\/\//.test(r.url)
      ? [
          {
            url: r.url,
            ...(typeof r.title === 'string' && r.title && { title: r.title }),
            ...(typeof r.by === 'string' && r.by.trim() && { by: r.by.trim() }),
          },
        ]
      : [],
  );
}

/** A short name for a report link: "GitHub #17", "Hugging Face #3", else its host. */
export function reportLabel(url: string): string {
  const gh = url.match(/^https:\/\/github\.com\/[^/]+\/[^/]+\/(?:issues|pull|discussions)\/(\d+)/);
  if (gh) return `GitHub #${gh[1]}`;
  const hf = url.match(/^https:\/\/huggingface\.co\/.+\/discussions\/(\d+)/);
  if (hf) return `Hugging Face #${hf[1]}`;
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** The credits of an issue's `credits` JSON: each entry with a name, and its link when it has one. */
export function creditsOf(json: unknown): Credit[] {
  if (!Array.isArray(json)) return [];
  return json.flatMap((c: { name?: unknown; url?: unknown }) =>
    typeof c?.name === 'string' && c.name.trim()
      ? [{ name: c.name.trim(), ...(typeof c.url === 'string' && c.url && { url: c.url }) }]
      : [],
  );
}

/** An issue with its sample. `graded`: the sample's graded replies now. `found`: the failed and
 * graded replies when the review found the issue. */
export type KnownErrorItem = {
  id: string;
  href: string;
  split: string;
  sourceId: string;
  graded: number;
  found: string | null;
  kind: string;
  status: IssueStatus;
  effect: string;
  /** Null when the reader cannot read the eval's samples: a note can quote its sample. */
  note: string | null;
  source: string;
  /** Who found it, when someone outside the staff reported it. */
  credits: Credit[];
  /** Its reports to the dataset maintainers. */
  reports: IssueReport[];
  /** Set in lists of more than one eval. */
  eval?: { slug: string; name: string; version: string };
};
