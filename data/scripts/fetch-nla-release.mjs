// Reads the scores that Bazzani and Mossing published with their paper (nla-release,
// figures/work/evals) and writes data/extracted/methods/nla-release.json: one artifact for each NLA
// design, with the mean of its three training seeds on each eval. These are version 1.0 of the
// NLABench evals. Downloads are cached in data/cache/nla-release/.
//   node data/scripts/fetch-nla-release.mjs
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const REPO = "safety-research/nla-release";
const COMMIT = JSON.parse(
  readFileSync(join(ROOT, "evals", "nlabench", "pins.json"), "utf8"),
).nlaRelease.commit;
const DIR = "figures/work/evals";
const TREE = `https://github.com/${REPO}/tree/${COMMIT}/${DIR}`;
const CACHE = join(ROOT, "data", "cache", "nla-release", COMMIT.slice(0, 8));
const OUT = join(ROOT, "data", "extracted", "methods", "nla-release.json");
const SUBJECT = "Qwen/Qwen3-8B";
const VERSION = "1.0";
const SEEDS = [1, 2, 3];

// `run`: the name in the release. `step`: the checkpoint of the paper's comparisons. The Supervised
// NLA starts from step 500 of the Attention-Pooled NLA.
const DESIGNS = [
  { variant: "nla", name: "NLA", run: "baseline", step: 500, slots: 1 },
  {
    variant: "multilayer-nla",
    name: "Multilayer NLA",
    run: "multilayer",
    step: 500,
    slots: 28,
  },
  {
    variant: "pooled-nla",
    name: "Attention-Pooled NLA",
    run: "attnpool",
    step: 500,
    slots: 29,
  },
  {
    variant: "supervised-nla",
    name: "Supervised NLA",
    run: "supervised",
    step: 50,
    after: 500,
    slots: 29,
  },
];

const inputs = {};
async function load(path) {
  const file = join(CACHE, path);
  if (!existsSync(file)) {
    const url = `https://raw.githubusercontent.com/${REPO}/${COMMIT}/${DIR}/${path}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error(`${url}: ${res.status}`);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, Buffer.from(await res.arrayBuffer()));
  }
  const raw = readFileSync(file);
  inputs[path] = createHash("sha256").update(raw).digest("hex");
  return JSON.parse(raw);
}

const mean = (xs) => xs.reduce((a, b) => a + b, 0) / xs.length;
const variance = (xs) =>
  xs.reduce((a, x) => a + (x - mean(xs)) ** 2, 0) / (xs.length - 1);

/** The mean over the groups of the mean of each group. */
function balanced(rows) {
  const groups = Map.groupBy(rows, ([group]) => group);
  return mean([...groups.values()].map((g) => mean(g.map(([, v]) => v))));
}

const latent = await load("latent/cell_scores.json");
const hint = await load("hint/summary.json");
const math = (await load("math/grades.json")).cells;
const claims = (await load("claims/claims.json")).res;
const steer = await load("trajectories/peritem/steer.json");

/** The score of one checkpoint on each metric, with its number of items. Null: not published. */
async function scores({ run }, cell) {
  const taboo = await load(`taboo/judged_${cell}.json`);
  const labels =
    run === "supervised"
      ? (await load(`claims/claims_${cell}.json`)).res[cell]
      : claims[cell];
  const docs = labels && Object.values(labels);
  const shares = docs
    ?.map((doc) => {
      const of = (l) =>
        doc.filter((c) => c.category === "text" && c.label === l).length;
      return [of("CORRECT"), of("INCORRECT")];
    })
    .filter(([a, b]) => a + b)
    .map(([a, b]) => a / (a + b));
  // [texts about the concept, texts] at strength 1 for each concept and carrier.
  const steering = steer.cells[cell]
    ? steer.item_ids.flatMap((id, i) => {
        const v = steer.cells[cell][i];
        return v?.[1] ? [[id.split("|")[0], v[0] / v[1]]] : [];
      })
    : (await load(`steering/peritem/steer_${cell}.json`)).docs.map((d) => [
        d.gold,
        d.credit,
      ]);
  const solved = Object.values(math[cell] ?? {})
    .filter((v) => v.length === 5 && v.every(Boolean))
    .map((v) => +v.some((x) => x === "mechanism" || x === "worked"));
  const [blog, period] = [latent.blog[cell], latent.period[cell]];
  return {
    "nla-latent-knowledge": {
      n: blog.n + period.n,
      metrics: {
        latent_knowledge: (blog.score + period.score) / 2,
        author_age: blog.score,
        historical_period: period.score,
      },
    },
    "nla-claim-accuracy": shares && {
      n: docs.length,
      metrics: { claim_accuracy: mean(shares) },
    },
    "nla-hint-influence": {
      n: hint[cell].n,
      metrics: { auroc: hint[cell].nla },
    },
    "nla-steering": {
      n: steering.length,
      metrics: { on_topic_rate: balanced(steering) },
    },
    "nla-math": solved.length && {
      n: solved.length,
      metrics: { pass_at_5: mean(solved) },
    },
    "nla-taboo": {
      n: taboo.length,
      metrics: { top3_accuracy: mean(taboo.map((t) => t.llm)) },
    },
  };
}

const runs = [];
for (const d of DESIGNS) {
  const seeds = [];
  for (const s of SEEDS)
    seeds.push(await scores(d, `${d.run}_s${s}_${d.step}`));
  runs.push(seeds);
}

// How much a score changes between training runs of one design: the standard deviation over the
// seeds, pooled over the designs, for each metric of each eval.
const spread = {};
for (const [slug, { metrics }] of runs
  .flat()
  .flatMap((s) => Object.entries(s).filter(([, v]) => v))) {
  if (spread[slug]) continue;
  const full = runs.filter((seeds) => seeds.every((s) => s[slug]));
  spread[slug] = Object.fromEntries(
    Object.keys(metrics).map((k) => [
      k,
      +Math.sqrt(
        mean(
          full.map((seeds) => variance(seeds.map((s) => s[slug].metrics[k]))),
        ),
      ).toFixed(4),
    ]),
  );
}

const artifacts = [];
for (const [i, d] of DESIGNS.entries()) {
  const seeds = runs[i];
  const blocks = d.slots === 1 ? "24" : "8-35";
  artifacts.push({
    key: `nla-release/qwen/qwen3-8b/${d.variant}`,
    method: "natural-language-autoencoders",
    variant: d.variant,
    displayName: `${d.name} of Qwen3-8B, Mean of ${SEEDS.length} Seeds`,
    subject: SUBJECT,
    sites: [{ role: "read", source: `blocks ${blocks}` }],
    params: {
      blocks,
      slots: d.slots,
      trainingSteps: d.step + (d.after ?? 0),
      trainingRuns: SEEDS.length,
    },
    ...(d.variant === "nla" && {
      credits: [
        {
          name: "Bazzani and Mossing",
          url: "https://arxiv.org/abs/2611.19507",
        },
      ],
    }),
    sourceUrl: `https://github.com/${REPO}`,
    results: Object.keys(seeds[0])
      .filter((slug) => seeds.every((s) => s[slug]))
      .map((slug) => ({
        eval: slug,
        version: VERSION,
        sourceUrl: TREE,
        metrics: Object.fromEntries(
          Object.keys(seeds[0][slug].metrics).map((k) => [
            k,
            +mean(seeds.map((s) => s[slug].metrics[k])).toFixed(4),
          ]),
        ),
        // The standard error of a mean over the seeds.
        stderr: Object.fromEntries(
          Object.entries(spread[slug]).map(([k, sd]) => [
            k,
            +(sd / Math.sqrt(SEEDS.length)).toFixed(4),
          ]),
        ),
        n: Math.min(...seeds.map((s) => s[slug].n)),
      })),
  });
}

writeFileSync(
  OUT,
  `${JSON.stringify({ source: { repo: `https://github.com/${REPO}`, commit: COMMIT, inputs }, spread, artifacts }, null, 2)}\n`,
);
for (const a of artifacts)
  console.log(
    a.displayName,
    Object.assign({}, ...a.results.map((r) => r.metrics)),
  );
