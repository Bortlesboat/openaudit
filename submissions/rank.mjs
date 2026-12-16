// Shows where your results would rank on the leaderboard of their harness
// (evals/<harness>/leaderboard.json), before you submit, and why an artifact would not rank. It is
// a preview: only our run of your variant goes on the site, and the board can change.
//   node submissions/rank.mjs <submission folder> [--name "My variant"]
//   node submissions/rank.mjs <results.json> [--name "My variant"]
// The folder gives each artifact's params (as the target L0 and seed), which some evals rank by.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { METHODS } from "./check.mjs";
import {
  better,
  evalBoard,
  loadData,
  median,
  ranked,
} from "./leaderboards.mjs";
import {
  methodSetup,
  point,
  rankNotes,
  seededView,
  typedParams,
} from "./site-views.mjs";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const YOU = "(your results)";
const MINE = "your-variant";

/** The rules of the harness of a results.json schema. */
function harnessOf(schema) {
  for (const hs of Object.values(METHODS)) {
    for (const h of hs) if (h.results === schema) return h;
  }
  return null;
}

/** Your rank on each model, and over models, for each eval of the board with no rank rule. */
export function preview(results, board) {
  const runs = Object.entries(results.runs ?? {});
  return board.evals
    .filter((e) => !e.rule)
    .map((e) => {
      const key = e.metric.key;
      const mine = runs.flatMap(([model, run]) => {
        const r = run.evals?.[e.slug];
        const value = r?.version === e.version ? r.metrics?.[key] : undefined;
        if (typeof value !== "number") return [];
        return [{ model, value, full: run.tier === "full" && !run.partial }];
      });
      const models = mine.map((m) => {
        const rows = (e.models[m.model] ?? []).filter((c) => !c.baseline);
        const rank =
          1 +
          rows.filter((c) => better(e.metric.direction, c.value, m.value))
            .length;
        const best = ranked(rows, e.metric.direction)[0];
        return { ...m, rank, of: rows.length + 1, best: best ?? null };
      });

      let overall = null;
      const core = e.coreModels;
      // Only full runs on the board's models count over models.
      const used = mine.filter(
        (m) => m.full && (core ? core.includes(m.model) : e.models[m.model]),
      );
      const missing = core
        ? core.filter((c) => !used.some((m) => m.model === c))
        : [];
      if (used.length && !missing.length) {
        const value = median(used.map((m) => m.value));
        const rows = e.overall.filter((r) => !r.baseline);
        overall = {
          value,
          rank:
            1 +
            rows.filter((r) => better(e.metric.direction, r.median, value))
              .length,
          of: rows.length + 1,
          // With no core models, each variant's median is over its own models.
          sameModels: Boolean(core),
        };
      }
      return { eval: e, models, overall, missing };
    });
}

/** Your artifacts as the seed has them: from a submission folder (params from submission.json,
 * each run from results.json or runs/, by its file's sha256), else from a results.json. */
export function yourArtifacts(path, rules) {
  const runsOf = (r) => Object.entries(r?.runs ?? {});
  const read = (p) => JSON.parse(readFileSync(p, "utf8"));
  const full = (run) => run.tier === "full" && !run.partial;
  const artifact = (model, run, params) => ({
    method: rules.method ?? rules.methods?.[0],
    variant: MINE,
    subject: model,
    sites: run.sites ?? [],
    params,
    full: full(run),
    results: Object.entries(run.evals ?? {}).map(([e, x]) => ({
      eval: e,
      version: x.version,
      metrics: x.metrics,
    })),
  });
  if (!statSync(path).isDirectory()) {
    return runsOf(read(path)).map(([model, run]) => artifact(model, run, {}));
  }
  const s = read(join(path, "submission.json"));
  const files = [join(path, "results.json")];
  const runsDir = join(path, "runs");
  if (existsSync(runsDir))
    for (const f of readdirSync(runsDir).sort())
      if (f.endsWith(".json")) files.push(join(runsDir, f));
  const runs = files
    .filter((f) => existsSync(f))
    .flatMap((f) => runsOf(read(f)));
  return (s.artifacts ?? []).flatMap((a) => {
    const run = runs.find(
      ([model, r]) =>
        model === a.model && r[rules.artifact]?.sha256 === a.sha256,
    )?.[1];
    const params = typedParams(a.params, artifact("", {}, {}).method);
    return run ? [artifact(a.model, run, params)] : [];
  });
}

/** For each eval with a rank rule: the board with your artifacts in it, your place in each
 * model's default view and in the site's, and why your artifacts would not rank. */
export function ruledPreview(yours, rules, board, data = loadData()) {
  const method = yours[0]?.method;
  if (!method) return [];
  const methods = {
    ...data.methods,
    [method]: {
      ...data.methods[method],
      variants: {
        ...data.methods[method].variants,
        [MINE]: { slug: MINE, displayName: YOU },
      },
    },
  };
  const used = yours.filter((a) => a.full);
  return board.evals
    .filter((e) => e.rule)
    .flatMap((e) => {
      const mine = used.filter((a) =>
        a.results.some((r) => r.eval === e.slug && r.version === e.version),
      );
      if (!mine.length) return [];
      const withYou = evalBoard(
        e.slug,
        e.version,
        { methods, artifacts: [...data.artifacts, ...mine] },
        e.rule,
        rules.evals,
      );
      const place = (rows) => {
        const r = rows.filter((x) => !x.baseline);
        const i = r.findIndex((x) => x.variant === MINE);
        return i < 0
          ? null
          : { rank: r[i].rank, of: r.length, value: r[i].value };
      };
      const models = [...new Set(mine.map((a) => a.subject))].sort();
      return [
        {
          eval: e,
          models: models.map((m) => {
            const points = mine
              .filter((a) => a.subject === m)
              .map((a) => point(a, rules.evals, false));
            // A seeded eval: your place at each of your targets, as a reader who picks it.
            const all = [...data.artifacts, ...mine]
              .filter((a) => a.subject === m && a.method === method)
              .map((a) =>
                point(
                  a,
                  rules.evals,
                  Boolean(methods[method].variants[a.variant]?.baseline),
                ),
              )
              .filter((a) => methods[method].variants[a.variant]);
            const targets =
              e.rule.kind === "seeded"
                ? [
                    ...new Set(
                      points
                        .map((a) => a.params[e.rule.param])
                        .filter((t) => t !== undefined)
                        .map(String),
                    ),
                  ]
                : [];
            const byTarget = targets.map((t) => {
              const v = seededView(
                all,
                methodSetup(method).params,
                e.slug,
                e.metric.key,
                t,
              );
              return {
                at: v.at,
                place: place(ranked(v.rows, e.metric.direction)),
              };
            });
            return {
              model: m,
              byTarget,
              place: place(withYou.models[m] ?? []),
              at: withYou.at[m] ?? {},
              notes: rankNotes(
                e.rule,
                e.displayName,
                points,
                e.at[m] ?? {},
                e.same?.[m] ?? {},
              ),
            };
          }),
          overall: place(withYou.overall),
          view: withYou.view,
        },
      ];
    });
}

const fmt = (x) => (x == null ? "-" : x.toFixed(3));
const atText = (at) =>
  Object.entries(at)
    .map(([k, v]) => `${k} ${v}`)
    .join(", ");

function print(previews, ruled, name, fit) {
  for (const p of previews.filter((x) => x.models.length)) {
    const e = p.eval;
    console.log(
      `\n${e.displayName} ${e.version}: ${e.metric.displayName} (${e.metric.direction.replaceAll("_", " ")})`,
    );
    for (const m of p.models) {
      const tier = m.full ? "" : " (not a full run: do not submit it)";
      const place = m.best
        ? `rank ${m.rank} of ${m.of}; first now: ${m.best.variant} ${fmt(m.best.value)}`
        : "no other variant on this model yet";
      console.log(`  ${m.model}: ${fmt(m.value)}, ${place}${tier}`);
    }
    if (p.overall) {
      const note = p.overall.sameModels
        ? ""
        : " (the others are over their own models)";
      console.log(
        `  Over models: median ${fmt(p.overall.value)}, rank ${p.overall.rank} of ${p.overall.of}${note}`,
      );
    } else if (p.missing.length) {
      const others = fit ? " We fit your recipe on the others." : "";
      console.log(
        `  Over models: no rank. The board ranks on ${e.coreModels.length} core models, and has no full run of yours on ${p.missing.join(", ")}.${others}`,
      );
    } else {
      console.log(
        "  Over models: no rank. No full run on a model of the board.",
      );
    }
  }
  for (const p of ruled) {
    const e = p.eval;
    console.log(
      `\n${e.displayName} ${e.version}: ${e.metric.displayName} (${e.metric.direction.replaceAll("_", " ")}), ranked as on the site`,
    );
    for (const m of p.models) {
      const where = atText(m.at);
      console.log(
        m.place
          ? `  ${m.model}: ${fmt(m.place.value)} at ${where}, rank ${m.place.rank} of ${m.place.of}`
          : `  ${m.model}: not ranked at ${where || "the default view"}`,
      );
      for (const t of m.byTarget.filter(
        (x) => x.place && atText(x.at) !== where,
      )) {
        console.log(
          `    at ${atText(t.at)}: ${fmt(t.place.value)}, rank ${t.place.rank} of ${t.place.of}`,
        );
      }
      for (const n of m.notes) console.log(`    - ${n}`);
    }
    console.log(
      p.overall
        ? `  The site's default view (${p.view.model}, ${atText(p.view.at)}): rank ${p.overall.rank} of ${p.overall.of}`
        : `  The site's default view (${p.view?.model}, ${atText(p.view?.at ?? {})}): not ranked`,
    );
  }
  const none = previews.filter((x) => !x.models.length);
  if (none.length && !ruled.length) {
    const names = none.map((x) => `${x.eval.displayName} ${x.eval.version}`);
    console.log(`\nNo result of ${name} on: ${names.join(", ")}.`);
  }
  console.log(
    "\nA preview only: we run each variant again, and only our run goes on the site.",
  );
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [path, ...rest] = process.argv.slice(2);
  if (!path) {
    console.error(
      'usage: node submissions/rank.mjs <submission folder | results.json> [--name "My variant"]',
    );
    process.exit(2);
  }
  const at = rest.indexOf("--name");
  const name = at >= 0 ? rest[at + 1] : YOU;
  const folder = statSync(path).isDirectory();
  const resultsPath = folder ? join(path, "results.json") : path;
  const results = JSON.parse(readFileSync(resultsPath, "utf8"));
  const rules = harnessOf(results.schema);
  if (!rules) {
    console.error(
      `${resultsPath}: no harness has the schema ${JSON.stringify(results.schema)}`,
    );
    process.exit(1);
  }
  const boardPath = join(ROOT, rules.harness, "leaderboard.json");
  if (!existsSync(boardPath)) {
    console.error(`${rules.harness} has no leaderboard.json yet`);
    process.exit(1);
  }
  const board = JSON.parse(readFileSync(boardPath, "utf8"));
  console.log(
    `${name} on the ${rules.harness} leaderboard of ${board.updated}`,
  );
  const ruled = ruledPreview(yourArtifacts(path, rules), rules, board);
  if (!folder && ruled.length) {
    console.log(
      "\nSome evals rank by the artifacts' params (as the target L0 and seed). Give the submission folder for them.",
    );
  }
  print(preview(results, board), ruled, name, Boolean(rules.fit));
}
