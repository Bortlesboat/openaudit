import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import {
  boardMarkdown,
  harnessBoard,
  loadData,
  ranked,
  withBoard,
} from "./leaderboards.mjs";
import { preview, ruledPreview } from "./rank.mjs";
import { interpolateAt, rankNotes, rankRules } from "./site-views.mjs";

const ROOT = fileURLToPath(new URL("..", import.meta.url));

const row = (variant, value, baseline = false) => ({
  method: "m",
  variant,
  value,
  baseline,
});

test("ranks: ties share a rank, baselines get none, best first", () => {
  const rows = ranked(
    [row("a", 0.5), row("b", 0.9), row("c", 0.5), row("base", 0.95, true)],
    "higher_is_better",
  );
  assert.deepEqual(
    rows.map((r) => [r.variant, r.rank]),
    [
      ["base", null],
      ["b", 1],
      ["a", 2],
      ["c", 2],
    ],
  );
  const low = ranked([row("a", 0.2), row("b", 0.1)], "lower_is_better");
  assert.deepEqual(
    low.map((r) => [r.variant, r.rank]),
    [
      ["b", 1],
      ["a", 2],
    ],
  );
});

test("each harness's leaderboard.json is up to date", () => {
  for (const name of readdirSync(join(ROOT, "evals"))) {
    const path = join(ROOT, "evals", name, "leaderboard.json");
    const { updated, ...saved } = JSON.parse(readFileSync(path, "utf8"));
    assert.deepEqual(
      saved,
      harnessBoard(join(ROOT, "evals", name)),
      `${name}: run node submissions/leaderboards.mjs`,
    );
    assert.match(updated, /^\d{4}-\d{2}-\d{2}$/);
  }
});

test("boards show only public evals and variants", () => {
  const seed = (...path) =>
    JSON.parse(readFileSync(join(ROOT, "data", "seed", ...path), "utf8"));
  const variants = new Map();
  for (const f of readdirSync(join(ROOT, "data", "seed", "methods"))) {
    const m = seed("methods", f);
    for (const v of m.variants)
      variants.set(`${m.method.slug}/${v.slug}`, v.visibility ?? "public");
  }
  for (const name of readdirSync(join(ROOT, "evals"))) {
    for (const e of harnessBoard(join(ROOT, "evals", name)).evals) {
      assert.equal(seed("evals", `${e.slug}.json`).eval.visibility, "public");
      const rows = [...e.overall, ...Object.values(e.models).flat()];
      for (const r of rows)
        assert.equal(variants.get(`${r.method}/${r.variant}`), "public");
    }
  }
});

test("a core-model eval ranks over models only the variants with each core model", () => {
  const board = harnessBoard(join(ROOT, "evals", "varied-deception"));
  const e = board.evals[0];
  assert.equal(e.coreModels.length, 9);
  for (const r of e.overall) assert.equal(r.models, 9);
});

test("the README part is the first section, and a new one replaces the old one", () => {
  const readme = "# H\n\nIntro.\n\n## Steps\n\nx\n\n## Submit\n\ny\n";
  const board = { evals: [] };
  const once = withBoard(readme, boardMarkdown(board, "2026-01-01", {}));
  assert.match(
    once,
    /^# H\n\nIntro\.\n\n## Leaderboard\n\n<!-- leaderboard:start -->[\s\S]*2026-01-01[^\n]*\n\n<!-- leaderboard:end -->\n\n## Steps/,
  );
  const twice = withBoard(once, boardMarkdown(board, "2026-02-02", {}));
  assert.equal(twice.match(/leaderboard:start/g).length, 1);
  assert.match(twice, /2026-02-02/);
});

test("the rank preview: each model, and over the core models", () => {
  const board = JSON.parse(
    readFileSync(
      join(ROOT, "evals", "varied-deception", "leaderboard.json"),
      "utf8",
    ),
  );
  const e = board.evals[0];
  const run = (value, tier = "full") => ({
    tier,
    partial: tier !== "full",
    evals: {
      [e.slug]: { version: e.version, metrics: { balanced_accuracy: value } },
    },
  });
  const one = preview({ runs: { [e.coreModels[0]]: run(1) } }, board)[0];
  assert.equal(one.models[0].rank, 1);
  assert.equal(one.overall, null);
  assert.equal(one.missing.length, e.coreModels.length - 1);

  const all = Object.fromEntries(e.coreModels.map((m) => [m, run(0)]));
  const last = preview({ runs: all }, board)[0];
  assert.equal(last.overall.rank, last.overall.of);
  assert.equal(
    last.overall.of,
    e.overall.filter((r) => !r.baseline).length + 1,
  );

  all[e.coreModels[0]] = run(1, "smoke");
  assert.equal(preview({ runs: all }, board)[0].overall, null);
});

const SAE = join(ROOT, "evals", "sparse-autoencoders");
const saeRules = () =>
  JSON.parse(readFileSync(join(SAE, "submission", "rules.json"), "utf8"));

test("values between points on a log-x axis, none outside them", () => {
  const pts = [
    { x: 10, y: 0 },
    { x: 1000, y: 1 },
  ];
  assert.equal(interpolateAt(pts, 10), 0);
  assert.ok(Math.abs(interpolateAt(pts, 100) - 0.5) < 1e-12);
  assert.equal(interpolateAt(pts, 5), null);
  assert.equal(interpolateAt(pts, 2000), null);
});

test("the SAE rank rules: the grid of the seeded variants, and the suite's matched rule", () => {
  const rules = saeRules();
  const rule = rankRules(rules)["synth-sae-bench-16k"];
  const { methods, artifacts } = loadData();
  const variants = methods["sparse-autoencoders"].variants;
  const counts = new Map();
  for (const a of artifacts) {
    if (a.method !== "sparse-autoencoders" || variants[a.variant]?.baseline)
      continue;
    if (!a.results.some((r) => r.eval === "synth-sae-bench-16k")) continue;
    if (a.params.seed === undefined || a.params[rule.param] === undefined)
      continue;
    const k = `${a.variant}|${a.params[rule.param]}`;
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  const targets = new Set(
    [...counts.keys()].map((k) => Number(k.split("|")[1])),
  );
  assert.deepEqual(
    [...targets].sort((a, b) => a - b),
    rule.targets,
  );
  assert.equal(Math.max(...counts.values()), rule.seeds);
  const matched = rankRules(rules)["sae-bench-scr"];
  assert.equal(matched.kind, "matched");
  assert.ok(matched.targets.includes(matched.default));
});

test("a ruled eval ranks the site's default view: where the most variants are, the mean over seeds", () => {
  const board = harnessBoard(SAE);
  const e = board.evals.find((x) => x.slug === "synth-sae-bench-16k");
  const rule = rankRules(saeRules())["synth-sae-bench-16k"];
  // The target with the most variants, of the grid.
  const shown = e.view.at[rule.param];
  assert.ok(rule.targets.map(String).includes(shown));
  const variantsAt = (t) =>
    new Set(
      loadData()
        .artifacts.filter(
          (a) =>
            a.method === "sparse-autoencoders" &&
            String(a.params?.[rule.param]) === t &&
            a.results?.some((r) => r.eval === "synth-sae-bench-16k"),
        )
        .map((a) => a.variant),
    ).size;
  for (const t of rule.targets.map(String))
    assert.ok(variantsAt(t) <= variantsAt(shown));
  for (const r of e.overall) assert.equal(r.seeds, rule.seeds);
  const scr = board.evals.find((x) => x.slug === "sae-bench-scr");
  assert.equal(scr.view.at.l0, rankRules(saeRules())["sae-bench-scr"].default);
  assert.ok(scr.overall.some((r) => r.rank === 1));
});

test("the rank preview of a ruled eval: a full grid ranks, an SAE with no target L0 does not", () => {
  const rules = { ...saeRules(), harness: "evals/sparse-autoencoders" };
  const board = harnessBoard(SAE);
  const sae = (params, mcc) => ({
    method: "sparse-autoencoders",
    variant: "your-variant",
    subject: "decoderesearch/synth-sae-bench-16k-v2",
    sites: [],
    params: { width: 4096, trainingSamples: 200000000, ...params },
    full: true,
    results: [
      {
        eval: "synth-sae-bench-16k",
        version: "16k-v2",
        metrics: { mcc, l0: 25 },
      },
    ],
  });
  const shown = board.evals.find((x) => x.slug === "synth-sae-bench-16k").view
    .at.targetL0;
  const grid = [0, 1, 2, 3, 4].map((seed) =>
    sae({ targetL0: Number(shown), seed }, 1),
  );
  const [best] = ruledPreview(grid, rules, board);
  assert.equal(best.overall.rank, 1);
  assert.deepEqual(best.models[0].notes, []);

  const [none] = ruledPreview([sae({ seed: 0 }, 1)], rules, board);
  assert.equal(none.overall, null);
  assert.match(none.models[0].notes.join(" "), /no targetL0/);
});

test("rank notes of a matched suite: L0s that span no target, or not the default, and another width", () => {
  const rule = rankRules(saeRules())["sae-bench-scr"];
  const view = { sites: "resid_post.12", width: "16384", l0: 80 };
  const sae = (l0, width = 16384) => ({
    params: { width },
    values: { "sae-bench-core:l0": l0 },
  });
  const notes = (...ps) => rankNotes(rule, "SAEBench", ps, view).join("\n");
  assert.match(notes(sae(20), sae(30)), /spans no target/);
  assert.match(
    notes(sae(100), sae(200)),
    /does not span L0 80|does not span l0 80/,
  );
  assert.match(
    notes(sae(50, 4096), sae(100, 4096)),
    /default view is width 16384/,
  );
  assert.equal(notes(sae(50), sae(100)), "");
});
