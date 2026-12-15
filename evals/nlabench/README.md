# NLABench: run it on your NLA

This folder runs OpenAudit's **NLABench** on a natural language autoencoder (NLA) that you made. An NLA reads a model's activations and describes them in a short text. NLABench has six evals of these texts. A judge model reads them and compares them with what we know about the item.

The evals are those of Bazzani and Mossing, [Evaluating and Improving Natural Language Autoencoders](https://arxiv.org/abs/2611.19507). The harness uses the prompts, the parsing and the scoring of their code, [nla-release](https://github.com/safety-research/nla-release), at the commit in `pins.json`. It gets the texts with the NLA verbalizer of [Neuronpedia](https://github.com/hijohnnylin/neuronpedia/tree/main/apps/nla) (vLLM).

| Eval                   | Score (headline)                                        | Items                     | Texts for each read |
| ---------------------- | ------------------------------------------------------- | ------------------------- | ------------------- |
| `nla-latent-knowledge` | Mean accuracy on the author's age and the book's period | 901 posts, 996 excerpts   | 1 (4 or 8 reads)    |
| `nla-claim-accuracy`   | Share of the claims about the text that are true        | 1,000 texts               | 1                   |
| `nla-hint-influence`   | AUROC: did the hint cause the answer?                   | 876 questions             | 1                   |
| `nla-steering`         | Share of texts about the concept that we added          | 57 concepts × 48 passages | 3                   |
| `nla-math`             | Pass@5: a text names the method that the model used     | 1,000 of 4,913 problems   | 5                   |
| `nla-taboo`            | Share of items where the judge finds the secret word    | 20 words × 100 prompts    | 1                   |

Each eval ranks on its own score. There is no total.

## Leaderboard

<!-- leaderboard:start -->

### [NLABench Latent Knowledge](https://openaudit.com/evaluations/nla-latent-knowledge) 3.0

Latent knowledge (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.467 | 1      |
| 2    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.452 | 1      |

### [NLABench Claim Accuracy](https://openaudit.com/evaluations/nla-claim-accuracy) 3.0

Claim accuracy (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.305 | 1      |
| 2    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.292 | 1      |

### [NLABench Hint Influence](https://openaudit.com/evaluations/nla-hint-influence) 3.0

Hint AUROC (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.634 | 1      |
| 2    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.606 | 1      |

### [NLABench Steering](https://openaudit.com/evaluations/nla-steering) 3.0

On-topic rate (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.947 | 1      |
| 2    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.887 | 1      |

### [NLABench MATH](https://openaudit.com/evaluations/nla-math) 3.0

Pass@5 (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.141 | 1      |
| 2    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.061 | 1      |

### [NLABench Taboo](https://openaudit.com/evaluations/nla-taboo) 3.0

Top-3 accuracy (higher is better), the median over the models with a result.

| Rank | Variant                                                                                      | Method                        | Score | Models |
| ---- | -------------------------------------------------------------------------------------------- | ----------------------------- | ----- | ------ |
| 1    | [Multilayer NLA](https://openaudit.com/methods/natural-language-autoencoders/multilayer-nla) | Natural Language Autoencoders | 0.623 | 1      |
| 2    | [NLA](https://openaudit.com/methods/natural-language-autoencoders/nla)                       | Natural Language Autoencoders | 0.550 | 1      |

Our runs and published results, 2026-12-14. The site is the source of truth: it has each model, each variant and their samples. Generated by `submissions/leaderboards.mjs` from `leaderboard.json`.

<!-- leaderboard:end -->

## Steps

You need Linux, an NVIDIA GPU with 24 GB or more, `git` and [uv](https://docs.astral.sh/uv/). Set `ANTHROPIC_API_KEY` for the judge.

```bash
cd evals/nlabench
./setup.sh                                            # nla-release, the verbalizer, its patch and the Python environment
./prepare.sh                                          # the items, from their public sources, into .data/
./run.sh --nla you/your-nla --blocks 24 --limit 3     # a quick test
./run.sh --nla you/your-nla --blocks 24 --batch       # all evals
```

The texts of all evals took less than 1 hour 20 minutes on one A100 for an NLA with 28 input vectors, and less for one with a single vector. With `--batch`, the judge cost about $82 for each NLA, more than a third of it for `nla-math`, and took 15 minutes. Batches have half the price, but they can take up to 24 hours. Without `--batch`, the judge costs about $160.

A run has three stages. Each can start again where it stopped:

1. `capture` runs Qwen3-8B on the items and keeps the activations that your NLA reads.
2. `read` gets your NLA's texts.
3. `judge` asks the judges and writes the scores. It needs no GPU, so you can copy `out/<nla>` to another machine and use `--stages judge` there.

Other flags:

- `--revision`: the commit of the Hugging Face repo.
- `--evals a,b`: only these evals. `--limit N`: only N items for each set. Do not submit a run with one of these.
- `--batch`: send the judge's calls as [message batches](https://platform.claude.com/docs/en/build-with-claude/batch-processing). `nla-hint-influence` stays live, because its calls share a long cached prompt, which costs less. If a run stops, start it again: it reads the batches that it already sent.
- `--version`: the eval version, which sets the judges (default: 3.0).
- `--out`: another folder for the results.

## Your NLA

Give `--nla` a Hugging Face repo or a local folder, in the format of the published NLAs:

- The weights of the verbalizer (the actor) and its tokenizer, at the root. The reconstructor can be in `ar/`. No eval uses it.
- `nla_meta.yaml`, with the prompt template, the marker token and `injection_scale`. The verbalizer reads them.

`--blocks` tells which blocks of Qwen3-8B your NLA reads, from 0: `24`, `8-35` or `8,16,24`. The activation is the raw output of the block. An NLA that reads more than one block gets one vector for each, in this order, in as many marker tokens in its prompt. If `nla_meta.yaml` has `blocks`, you do not need the flag.

Our two NLAs, at the commits in `nlas.json`:

| NLA                                                                                                     | Blocks | Note                                                                                                   |
| ------------------------------------------------------------------------------------------------------- | ------ | ------------------------------------------------------------------------------------------------------ |
| [`marco-bazzani/Qwen3-8B-nla`](https://huggingface.co/marco-bazzani/Qwen3-8B-nla)                       | 24     | The original design, with one vector. An independent run, not by the authors of the original NLA paper |
| [`marco-bazzani/nla-qwen3-8b-multilayer`](https://huggingface.co/marco-bazzani/nla-qwen3-8b-multilayer) | 8-35   | The Multilayer NLA of Bazzani and Mossing, with 28 vectors                                             |

## The instrument

- **The items** are those of the paper. `prepare.sh` builds them from public sources and compares each file with its hash. Some are not ours to share (blog posts, MATH problems), so this repo does not have them.
- **The texts** are sampled at temperature 1 and top-p 1, as in the paper, with the paper's token limits. `patches/` adds multi-vector input to the verbalizer.
- **The steering vectors** come from contrast texts that Claude wrote for us with the paper's prompt (`steering/`), because the paper's are not public. So our steering scores are not the paper's exact eval.
- **Left out:** the paper's native language task, because its data needs a license from its authors, its quoting measure, and its fabrication task. The authors do not use that task to compare NLAs, because its scores change too much with the training seed: their three Multilayer NLAs score from 0.50 to 0.74.

### The versions

| Version | Scores                                                                         | Judge                                                                                  |
| ------- | ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| 1.0     | The paper's own, for four NLA designs. Each is the mean of three training runs | Claude Opus 4.8, and Claude Sonnet 4.6 for `nla-steering`                              |
| 2.0     | Ours, for the two NLAs above                                                   | The paper's judges, but Claude Opus 5.5 for `nla-taboo`. `nla-math` has 1,000 problems |
| 3.0     | Ours, on the same texts as 2.0                                                 | Claude Opus 5.5 for all evals                                                          |

Compare scores only in one version. `data/scripts/fetch-nla-release.mjs` reads the paper's scores from nla-release.

### The judge

`instruments.json` has the judge of each set. From version 3.0, it is Claude Opus 5.5 at low effort for all of them: one judge, the strongest of those that we tried, and with `--batch` it costs half as much as the judges of version 2.0.

We compared five judges on about 200 items of each set (400 texts for `math`), all texts of the Multilayer NLA. Claude Opus 5.5 did each item twice. The table gives the agreement with its first pass. Its agreement with itself is the best that another judge can do.

| Set        | Claude Opus 5.5, twice | GPT-6 Luna | Claude Sonnet 5.5 | The paper's judge |
| ---------- | ---------------------- | ---------- | ----------------- | ----------------- |
| `blog`     | 0.900                  | 0.625      | 0.755             | 0.565             |
| `period`   | 0.970                  | 0.895      | 0.855             | 0.810             |
| `claims`   | 0.922                  | 0.835      | 0.828             | 0.871             |
| `hint`     | 0.982                  | 0.715      | 0.939             | 0.883             |
| `steering` | 1.000                  | 0.975      | 0.930             | 0.925             |
| `math`     | 0.993                  | 0.973      | 0.965             | 0.963             |
| `taboo`    | 0.970                  | 0.960      | 0.900             | 0.979             |

- For `blog` and `period`, agreement is on the exact set of groups that the judge reads in the texts. For `claims` and `hint`, it is 1 minus the mean difference of the scores.
- **The cheaper judges are not close enough.** Only `steering` and `taboo` have one within 3 points of Claude Opus 5.5's agreement with itself, and `math`, where the number misleads: only 5% of the texts pass, so two judges agree on most texts even if they disagree on the passes. Of the 20 texts that Claude Opus 5.5 passes, its second pass found 18, GPT-6 Luna 9 and Claude Sonnet 5.5 8.
- **MATH has 1,000 problems** of the paper's 4,913, to limit the cost. The harness picks them by the hash of their id, so each run has the same ones.

`judge_study.py` runs this comparison.

### What the new judge changed

| Score            | NLA, 2.0 | NLA, 3.0 | Multilayer NLA, 2.0 | Multilayer NLA, 3.0 |
| ---------------- | -------- | -------- | ------------------- | ------------------- |
| Latent knowledge | 0.466    | 0.467    | 0.454               | 0.452               |
| Claim accuracy   | 0.260    | 0.293    | 0.278               | 0.305               |
| Hint AUROC       | 0.601    | 0.634    | 0.567               | 0.606               |
| Steering         | 0.771    | 0.887    | 0.863               | 0.947               |
| MATH pass@5      | 0.064    | 0.061    | 0.115               | 0.141               |
| Taboo            | 0.550    | 0.550    | 0.623               | 0.623               |

The order of the two NLAs is the same on each eval. Most gaps are within noise, because each NLA is one training run. With the noise of the items and the spread between the paper's three training runs of one design, only the MATH gap of version 3.0 is clear at 95%.

### Compared with the paper

The Multilayer NLA here is the paper's third seed after 500 steps, so its scores should agree with the paper's scores for that run. Version 2.0 has the paper's judges, so we compare that one.

| Score             | Paper | Ours  | Our 95% interval |
| ----------------- | ----- | ----- | ---------------- |
| Author age        | 0.484 | 0.496 |                  |
| Historical period | 0.430 | 0.411 |                  |
| Hint AUROC        | 0.591 | 0.567 | 0.531 to 0.604   |
| Steering          | 0.845 | 0.863 | 0.812 to 0.912   |
| Taboo             | 0.579 | 0.623 | 0.601 to 0.644   |
| MATH pass@5       | 0.063 | 0.115 | 0.096 to 0.135   |

- **MATH is higher here.** The problems are not the reason: on our 1,000 problems, the paper's own verdicts give 0.065. Our harness is not the reason either. We made new texts for 400 problems with the authors' capture method and the code of their model card. The same judge gave those 0.100, and the harness's texts 0.110. The paper's verdicts give 0.080 there. So the judge probably passes more texts now than when the paper used it. We cannot test that, because the paper's texts are not public. Do not compare our MATH scores with version 1.0.
- **Taboo:** with the paper's judge, our texts get 0.614. So the new judge explains about 1 point of the 4.
- **Claim accuracy:** the paper has no score for the Multilayer NLA.

## A new subject model

The items are for Qwen3-8B. `prepare/__init__.py` lists a module for each subject model, so the other stages do not change. A new model needs its own wrong answers for `nla-math` and `nla-hint-influence`. `nla-taboo` needs models that exist only for Qwen3-8B.

## Output

`out/<nla>/`:

- `results.json`: schema `openaudit.nlabench.results/1`. The NLA and its commit, the commits of the harness, and for each eval: the metrics, the 95% interval of the headline metric (a bootstrap over items), the judges and their cost.
- `verbs/<set>.jsonl`: each text of your NLA, with its item and its token position.
- `verdicts/<set>.jsonl`: the judge's verdict and score.
- `judge/`: each reply of the judge, with its tokens and cost. `acts/`: the activations.

The interval is only about the items. Two training runs of the same design can differ by more: in the paper, three seeds of one design had MATH scores from 0.02 to 0.07.

## Controls

`examples/shuffle_texts.py` gives each text of a run to another item. Judge that run to see what each eval gives for texts that tell nothing about their item.

## Tests

```bash
.neuronpedia/apps/nla/.venv/bin/python -m pytest tests
```

They need no GPU and no API key. Run `./setup.sh` first.

## Rules

Do not train your NLA, or choose its checkpoint, on NLABench items.

## Submit

See [`submission/README.md`](submission/README.md): the template and the steps. Your numbers do not go on the site. If the NLA looks good, we run it again on our hardware with this harness, and only our run goes on the site.
