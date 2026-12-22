// Shared by the extraction scripts: the quote match and every cited source in an extraction.

/** Text for quote matching: no case, spaces, punctuation or zero-width marks, so PDF layout does not matter. */
export const squash = (s) =>
  s
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\p{P}\p{S}\p{Z}\p{Cf}\s]+/gu, '');

/** Each `{ where, source }` in an extraction file that has a quote. */
export function* sources(data) {
  const all = [
    ...Object.entries(data.disclosures ?? {}).map(([k, v]) => [`/disclosures/${k}`, v.source]),
    ...(data.riskDecisions ?? []).map((r, i) => [`/riskDecisions/${i}`, r.source]),
    ...(data.topics ?? []).map((t, i) => [`/topics/${i} (${t.topic})`, t.source]),
    ...(data.testers ?? []).map((t, i) => [`/testers/${i}`, t.source]),
    ...(data.findings ?? []).map((f, i) => [`/findings/${i}`, f.source]),
    ...(data.evalResults ?? []).map((r, i) => [`/evalResults/${i} (${r.rawEvalName})`, r.source]),
  ];
  for (const [where, source] of all) if (source?.quote) yield { where, source };
}

/** The words for a count from 0 to 10, as cards write them ("twice", "did not solve any"). */
const COUNT_WORDS = [
  'zero|no|none|not|never|cannot|without',
  'one|once|single',
  'two|twice|double',
  'three',
  'four',
  'five',
  'six',
  'seven',
  'eight',
  'nine',
  'ten',
].map((words) => new RegExp(`\\b(?:${words})\\b`, 'i'));

/**
 * True when the quote has the result's value: as a number (45.3% is also 0.453), as a ratio (4/5 is
 * 0.8) or as a count in words. A minus sign does not count, because PDFs write it in many ways.
 */
export function quoteHasValue({ value, source }) {
  const v = Math.abs(value);
  const quote = source.quote.normalize('NFKC').replace(/\p{Cf}/gu, '').replace(/,(?=\d{3})/g, '');
  const digits = String(v).split('.')[1]?.length ?? 0;
  const numbers = [...quote.matchAll(/\d+(?:\.\d+)?|\.\d+/g)].map(([n]) => Number(n));
  const ratios = [...quote.matchAll(/(\d+)\s*\/\s*(\d+)/g)].map(([, a, b]) => a / b);
  return (
    numbers.some((n) => [n, n * 100, n / 100].some((x) => Math.abs(x - v) < 1e-9)) ||
    ratios.some((r) => r.toFixed(digits) === v.toFixed(digits)) ||
    COUNT_WORDS[v]?.test(quote) === true
  );
}

/** True when the number was read from a chart or an image, so its quote is only the caption. */
export const isFromImage = ({ source }) => /\([^)]*\b(?:image|chart)\b[^)]*\)/i.test(source.table ?? '');
