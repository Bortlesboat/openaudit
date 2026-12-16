// How the site ranks a method's variants on an eval where a variant has more than one artifact on
// a model, as in apps/web/lib/methods.ts (the site is the source of truth):
// - seeded (seededViews): the artifacts with a `seed` param. The first param that differs between
//   the variants' artifacts (the target L0) splits them into groups; each variant's value in a
//   group is its mean over its seeds. The default view is the group where the most variants are
//   ranked; a tie goes to the one nearest the middle.
// - matched (scorecardView): each variant's value at a target of the matched metric (an L0),
//   on straight lines between its artifacts on a log-x axis. The default view is the base (model
//   and site) with the most artifacts, the middle value of each other `groupBy` param (the width),
//   and the suite's default target.
// A harness names its rules in submission/rules.json `rank`. The other evals rank one artifact
// for each variant and model (leaderboards.mjs).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
export const SEED = "seed";

const readJson = (path) => JSON.parse(readFileSync(path, "utf8"));
const seed = (...path) => readJson(join(ROOT, "data", "seed", ...path));

export const valueKey = (evalSlug, metric) => `${evalSlug}:${metric}`;
const middle = (xs) => xs[Math.floor((xs.length - 1) / 2)];

/** As the site's mostRanked: of sorted `values`, the one where the most variants are ranked
 * (`count`); a tie goes to the one nearest the middle, then the lower one. */
export function mostRanked(values, count) {
  const mid = (values.length - 1) / 2;
  return values
    .map((v, i) => ({ v, i, n: count(v) }))
    .sort(
      (a, b) =>
        b.n - a.n || Math.abs(a.i - mid) - Math.abs(b.i - mid) || a.i - b.i,
    )[0]?.v;
}
const byValue = (a, b) => Number(a) - Number(b) || a.localeCompare(b);
const siteLabel = (sites) =>
  (sites ?? []).map((s) => s.address ?? s.source).join(", ");

/** The value of one `groupBy` key: `sites`, or a param key. '' when the artifact has none. */
export function groupValue(a, key) {
  if (key === "sites") return siteLabel(a.sites);
  const v = a.params?.[key];
  return v === undefined ? "" : String(v);
}

/** The rank rule of each eval of a harness, by eval slug, from its rules.json `rank`:
 * `{ kind: "seeded", param, targets, seeds }` or `{ kind: "matched", eval, metric, targets,
 * default }`, the matched rule from the suite's seed. */
export function rankRules(rules) {
  const out = {};
  const r = rules.rank ?? {};
  for (const e of r.seeded?.evals ?? []) {
    const { evals, ...rule } = r.seeded;
    out[e] = { kind: "seeded", ...rule };
  }
  if (r.matched) {
    const { matched } = seed("eval-suites", `${r.matched.suite}.json`);
    for (const e of Object.keys(rules.evals)) {
      if (seed("evals", `${e}.json`).eval.suite === r.matched.suite) {
        out[e] = { kind: "matched", suite: r.matched.suite, ...matched };
      }
    }
  }
  return out;
}

/** The params of a method in the site's order, and its `groupBy`. */
export function methodSetup(method) {
  const m = seed("methods", `${method}.json`);
  const keys = m.method.params.map((p) => p.key);
  for (const v of m.variants)
    for (const p of v.params ?? []) if (!keys.includes(p.key)) keys.push(p.key);
  return { params: keys, groupBy: m.method.compare?.groupBy ?? [] };
}

// submission.json gives each param as text ("4096", "200M"): the seed has the param's type.
const SUFFIX = { K: 1e3, M: 1e6, B: 1e9, T: 1e12 };

/** The params of a submitted artifact as the seed has them: each of the method's params, with its
 * type. `drop` gets each key that is not a param of the method. */
export function typedParams(params, method, drop = () => {}) {
  // A new method has no seed yet: its params stay as they are.
  let defs;
  try {
    defs = seed("methods", `${method}.json`).method.params;
  } catch {
    return { ...params };
  }
  const out = {};
  for (const [key, value] of Object.entries(params ?? {})) {
    const type = defs.find((p) => p.key === key)?.type;
    if (!type) {
      drop(key);
      continue;
    }
    out[key] = value;
    if (typeof value !== "string") continue;
    if (type === "boolean" && /^(true|false)$/.test(value)) {
      out[key] = value === "true";
    }
    const m = /^(-?[\d.]+(?:e-?\d+)?)\s*([KMBT]?)$/i.exec(value.trim());
    if ((type === "integer" || type === "number") && m) {
      const n = Number(m[1]) * (SUFFIX[m[2].toUpperCase()] ?? 1);
      if (Number.isFinite(n) && (type === "number" || Number.isInteger(n))) {
        out[key] = n;
      }
    }
  }
  return out;
}

/** An artifact as the views read it: its values by `eval:metric`, at the harness's versions. */
export function point(a, versions, baseline) {
  const values = {};
  for (const r of a.results ?? []) {
    if (versions[r.eval] === undefined) continue;
    if ((r.version ?? versions[r.eval]) !== versions[r.eval]) continue;
    for (const [k, v] of Object.entries(r.metrics ?? {})) {
      if (typeof v === "number" && Number.isFinite(v))
        values[valueKey(r.eval, k)] = v;
    }
  }
  return {
    method: a.method,
    variant: a.variant,
    baseline,
    subject: a.subject,
    sites: a.sites ?? [],
    params: a.params ?? {},
    values,
  };
}

const variantId = (a) => `${a.method}/${a.variant}`;

/** The mean of each variant over its seeds, in the group `choice` (default: where the most variants
 * are ranked), as seededViews. `points`: one model's artifacts. */
export function seededView(points, params, evalSlug, metric, choice) {
  const k = valueKey(evalSlug, metric);
  const mine = points.filter(
    (a) => a.params[SEED] !== undefined && a.values[k] != null,
  );
  const compared = mine.filter((a) => !a.baseline);
  const key = params.find(
    (p) =>
      p !== SEED && new Set(compared.map((a) => groupValue(a, p))).size > 1,
  );
  const fixed = (a) => !!key && a.baseline && groupValue(a, key) === "";
  const values = key
    ? [...new Set(mine.filter((a) => !fixed(a)).map((a) => groupValue(a, key)))]
        // As the site: an artifact with no value of the key is in no group.
        .filter((v) => v !== "")
        .sort(byValue)
    : [];
  const ranked = (v) =>
    new Set(
      compared.filter((a) => groupValue(a, key) === v).map((a) => variantId(a)),
    ).size;
  const value = key
    ? (values.find((v) => v === choice) ?? mostRanked(values, ranked) ?? "")
    : "";
  const groups = new Map();
  for (const a of mine) {
    if (key && !fixed(a) && groupValue(a, key) !== value) continue;
    const g = groups.get(variantId(a)) ?? { a, xs: [] };
    g.xs.push(a.values[k]);
    groups.set(variantId(a), g);
  }
  const rows = [...groups.values()].map(({ a, xs }) => ({
    method: a.method,
    variant: a.variant,
    baseline: a.baseline,
    value: xs.reduce((s, x) => s + x, 0) / xs.length,
    seeds: xs.length,
  }));
  // The params before the key: the same for each variant, or the key would be one of them.
  const same = {};
  for (const p of params.slice(0, key ? params.indexOf(key) : 0)) {
    const v = compared.length ? groupValue(compared[0], p) : "";
    if (p !== SEED && v !== "") same[p] = v;
  }
  return { at: key ? { [key]: value } : {}, same, values, rows };
}

/** The value on straight lines between points on a log-x axis. Null outside the points. */
export function interpolateAt(points, x) {
  for (let i = 0; i < points.length; i++) {
    const p = points[i];
    if (p.x === x) return p.y;
    const q = points[i + 1];
    if (q && p.x < x && x < q.x) {
      const t = (Math.log(x) - Math.log(p.x)) / (Math.log(q.x) - Math.log(p.x));
      return p.y + t * (q.y - p.y);
    }
  }
  return null;
}

const baseOf = (a, groupBy) =>
  groupBy.includes("sites")
    ? `${a.subject} @ ${siteLabel(a.sites)}`
    : a.subject;

/** Each variant's value at the matched target, in the default base and params, as
 * scorecardView with no choices. `points`: one model's artifacts, or all for the site's view. */
export function matchedView(
  points,
  groupBy,
  rule,
  evalSlug,
  metric,
  choices = {},
) {
  const xKey = valueKey(rule.eval, rule.metric);
  const k = valueKey(evalSlug, metric);
  const scored = new Set(
    points.filter((a) => a.values[xKey] != null).map((a) => baseOf(a, groupBy)),
  );
  const counts = new Map();
  for (const a of points) {
    const b = baseOf(a, groupBy);
    if (scored.has(b)) counts.set(b, (counts.get(b) ?? 0) + 1);
  }
  const bases = [...counts.keys()].sort(
    (a, b) => counts.get(b) - counts.get(a) || a.localeCompare(b),
  );
  const base = bases[0];
  if (!base) return { at: {}, base: null, rows: [] };
  const inBase = points.filter((a) => baseOf(a, groupBy) === base);
  const picked = {};
  for (const key of groupBy.filter((g) => g !== "sites")) {
    const vs = [
      ...new Set(
        inBase.filter((a) => !a.baseline).map((a) => groupValue(a, key)),
      ),
    ]
      .filter(Boolean)
      .sort(byValue);
    picked[key] = vs.find((v) => v === choices[key]) ?? middle(vs) ?? "";
  }
  const at =
    rule.targets.find((t) => String(t) === String(choices.at)) ?? rule.default;
  const group = inBase.filter(
    (a) =>
      a.baseline ||
      Object.entries(picked).every(([key, v]) => groupValue(a, key) === v),
  );
  const rows = [];
  for (const id of new Set(group.map(variantId))) {
    const mine = group.filter((a) => variantId(a) === id);
    const a = mine[0];
    let value;
    if (a.baseline) {
      value = mine.find((x) => x.values[k] != null)?.values[k] ?? null;
    } else {
      const series = mine
        .flatMap((x) => {
          const px = x.values[xKey];
          const py = x.values[k];
          return px != null && px > 0 && py != null ? [{ x: px, y: py }] : [];
        })
        .sort((p, q) => p.x - q.x);
      value = interpolateAt(series, at);
    }
    if (value == null) continue;
    rows.push({
      method: a.method,
      variant: a.variant,
      baseline: a.baseline,
      value,
      artifacts: mine.length,
    });
  }
  const sites = base.includes(" @ ") ? base.split(" @ ")[1] : undefined;
  return {
    at: { ...(sites && { sites }), ...picked, [rule.metric]: at },
    base,
    rows,
  };
}

/**
 * Why a submission's artifacts on one model would not rank, or would rank only in part, by the
 * eval's rule: a list of sentences. `points`: the submission's artifacts on the model with a
 * result on the eval. `view`: the site's default view of the model now (`at` of the board).
 */
export function rankNotes(rule, evalName, points, view = {}, same = {}) {
  const notes = [];
  if (!points.length) return notes;
  if (rule.kind === "seeded") {
    const p = rule.param;
    const list = rule.targets.join(", ");
    for (const [key, v] of Object.entries(same)) {
      const mine = [...new Set(points.map((a) => groupValue(a, key)))];
      if (mine.some((x) => x !== "" && x !== v)) {
        notes.push(
          `${key} ${mine.filter(Boolean).join(", ")}: the others all have ${key} ${v}. The site groups the variants by the first param that differs, so it would group them by ${key}, not ${p}. Give ${key} ${v}, or leave the param out.`,
        );
      }
    }
    const noSeed = points.filter((a) => a.params[SEED] === undefined).length;
    if (noSeed) {
      notes.push(
        `${noSeed} with no seed param. ${evalName} ranks the mean over seeds, so an artifact with no seed is not ranked. Give each a seed (0 to ${rule.seeds - 1}).`,
      );
    }
    const seeded = points.filter((a) => a.params[SEED] !== undefined);
    const noTarget = seeded.filter((a) => a.params[p] === undefined).length;
    if (noTarget) {
      notes.push(
        `${noTarget} with no ${p}. The site shows it but does not rank it with the others, which have each ${p} of ${list}. With no direct ${p} setting, choose the setting that lands near each ${p} by its measured L0 on your own samples, and give that ${p}.`,
      );
    }
    const byTarget = new Map();
    for (const a of seeded.filter((x) => x.params[p] !== undefined)) {
      const t = String(a.params[p]);
      byTarget.set(t, (byTarget.get(t) ?? 0) + 1);
    }
    for (const [t, n] of [...byTarget].sort(([a], [b]) => byValue(a, b))) {
      if (!rule.targets.map(String).includes(t)) {
        notes.push(
          `${p} ${t} is not one of ${list}: no other variant is there, so it is not ranked.`,
        );
      } else if (n < rule.seeds) {
        notes.push(
          `${p} ${t}: ${n} seed${n === 1 ? "" : "s"}. The others have ${rule.seeds}, and the site ranks your mean against theirs. Give ${rule.seeds} seeds.`,
        );
      }
    }
    const shown = view[p];
    if (byTarget.size && shown !== undefined && !byTarget.has(String(shown))) {
      notes.push(
        `No artifact at ${p} ${shown}, the site's default view: it ranks only where a reader picks your ${p}. The others have each of ${list}.`,
      );
    }
    return notes;
  }
  const xs = points
    .map((a) => a.values[valueKey(rule.eval, rule.metric)])
    .filter((x) => x != null && x > 0);
  if (xs.length) {
    const lo = Math.min(...xs);
    const hi = Math.max(...xs);
    const spanned = rule.targets.filter((t) => lo <= t && t <= hi);
    const range = `${rule.metric} ${fmt(lo)}${hi > lo ? ` to ${fmt(hi)}` : ""}`;
    if (!spanned.length) {
      notes.push(
        `Your ${range} spans no target (${rule.targets.join(", ")}). The site ranks at a matched ${rule.metric}, between your artifacts on a log scale, so it does not rank these. Give artifacts on both sides of a target.`,
      );
    } else if (!spanned.includes(rule.default)) {
      notes.push(
        `Your ${range} does not span ${rule.metric} ${rule.default}, the site's default view: it ranks only at ${spanned.join(", ")}.`,
      );
    }
  }
  for (const [key, v] of Object.entries(view)) {
    if (key === rule.metric || key === "sites") continue;
    const mine = new Set(points.map((a) => groupValue(a, key)));
    if (mine.has("")) {
      notes.push(
        `No ${key} param. The site compares artifacts of one ${key}: give it.`,
      );
    } else if (!mine.has(v)) {
      notes.push(
        `${key} ${[...mine].join(", ")}: the site's default view is ${key} ${v}, so these rank only where a reader picks your ${key}.`,
      );
    }
  }
  return notes;
}

const fmt = (x) => (x >= 10 ? x.toFixed(0) : x.toFixed(1));
