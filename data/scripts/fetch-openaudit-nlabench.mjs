// Reads our NLABench runs (evals/nlabench) and writes data/extracted/methods/openaudit-nlabench.json:
// one artifact for each NLA, with its metrics on each eval. The runs are in
// data/cache/nlabench/<version>/<score key>/results.json; nlabench-logs.py has their samples.
// Each score has a standard error with two parts: the run's bootstrap over the items (the headline
// metric), and the spread between training runs of one design, from fetch-nla-release.mjs (run that
// first), because we have one run of each NLA.
//   node data/scripts/fetch-openaudit-nlabench.mjs
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../..", import.meta.url));
const CACHE = join(ROOT, "data", "cache", "nlabench");
// The versions that we ran. Version 1.0 has the paper's scores (fetch-nla-release.mjs).
const VERSIONS = ["3.0", "2.0"];
const OUT = join(
  ROOT,
  "data",
  "extracted",
  "methods",
  "openaudit-nlabench.json",
);
const METHOD = "natural-language-autoencoders";
const HARNESS =
  "https://github.com/decoderesearch/openaudit/tree/main/evals/nlabench";
const BAZZANI = {
  name: "Marco Bazzani",
  url: "https://huggingface.co/marco-bazzani",
};

// `credits`: who trained it, when they are not the authors of the variant.
const NLAS = [
  {
    key: "nla",
    variant: "nla",
    name: "NLA",
    credits: [BAZZANI],
  },
  {
    key: "multilayer_nla",
    variant: "multilayer-nla",
    name: "Multilayer NLA",
    trainingSteps: 500,
  },
];

const readJson = (...path) =>
  JSON.parse(readFileSync(join(ROOT, ...path), "utf8"));
const { spread } = readJson("data", "extracted", "methods", "nla-release.json");
// A run can have an eval that left the suite.
const EVALS = new Set(
  readJson("data", "seed", "eval-suites", "nlabench.json").evalOrder,
);

/** The standard error of each metric. `interval`: 95%, of the headline metric, which is the first. */
const stderr = (slug, { metrics, interval: [low, high] }) =>
  Object.fromEntries(
    Object.keys(metrics).map((k, i) => {
      const items = i === 0 ? (high - low) / (2 * 1.96) : 0;
      return [k, +Math.hypot(items, spread[slug][k]).toFixed(4)];
    }),
  );

const inputs = {};
const artifacts = NLAS.map((n) => {
  const runs = VERSIONS.map((version) => {
    const path = `${version}/${n.key}/results.json`;
    const raw = readFileSync(join(CACHE, path));
    inputs[path] = createHash("sha256").update(raw).digest("hex");
    const [[subject, run]] = Object.entries(JSON.parse(raw).runs);
    if (run.tier !== "full" || run.partial)
      throw new Error(`${path}: a partial run`);
    return { version, subject, run };
  });
  const { subject, run } = runs[0];
  if (runs.some((r) => r.run.nla.sha256 !== run.nla.sha256))
    throw new Error(`${n.key}: the versions have different NLAs`);
  const { nla, revision, blocks, slots } = run.nla;
  return {
    key: `openaudit-nlabench/${subject.toLowerCase()}/${n.variant}`,
    method: METHOD,
    variant: n.variant,
    displayName: `${n.name} of ${subject.split("/")[1]}, ${slots === 1 ? "Block" : "Blocks"} ${blocks}`,
    subject,
    sites: [{ role: "read", source: `blocks ${blocks}` }],
    params: {
      blocks,
      slots,
      ...(n.trainingSteps && { trainingSteps: n.trainingSteps }),
      trainingRuns: 1,
    },
    ...(n.credits && { credits: n.credits }),
    license: "Apache-2.0",
    sourceUrl: `https://huggingface.co/${nla}/tree/${revision}`,
    results: runs.flatMap((r) =>
      Object.entries(r.run.evals)
        .filter(([slug]) => EVALS.has(slug))
        .map(([slug, e]) => ({
          eval: slug,
          version: r.version,
          sourceUrl: HARNESS,
          metrics: e.metrics,
          stderr: stderr(slug, e),
          n: Object.values(e.items).reduce((a, b) => a + b, 0),
        })),
    ),
  };
});

writeFileSync(
  OUT,
  `${JSON.stringify({ source: { harness: HARNESS, inputs }, artifacts }, null, 2)}\n`,
);
for (const a of artifacts) {
  for (const v of VERSIONS)
    console.log(
      a.displayName,
      v,
      Object.assign(
        {},
        ...a.results.filter((r) => r.version === v).map((r) => r.metrics),
      ),
    );
}
