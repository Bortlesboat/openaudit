# Submit a natural language autoencoder with NLABench

This folder has the template of an NLA submission. First read the general steps in [`submissions/README.md`](../../../submissions/README.md).

## Models

NLABench 3.0 runs only on `Qwen/Qwen3-8B`: its items are for that model. Your NLA must read Qwen3-8B.

## Steps

1. Put your NLA on Hugging Face, in the form that [`../README.md`](../README.md#your-nla) describes.
2. Run all evals on it, at that commit (`--revision`). Do not use `--limit` or `--evals`.
3. Copy `submission.json` to `submissions/natural-language-autoencoders/<variant>/` and fill it in. Copy the harness's `results.json` into the same folder.
4. Run `node submissions/check.mjs`. Then open a pull request.

## submission.json

The general fields are in `submissions/README.md`. For an NLA:

- `artifacts`: one NLA. An NLA has many files, so `url` is the link to the first weights file at its commit, for example `model-00001-of-00004.safetensors`. `sha256` is the hash of that file. `results.json` gives both under `nla` (`file` and `sha256`).
- `artifacts[].params`: `blocks` (the blocks that the NLA reads, as in `--blocks`), `slots` (the number of vectors that it gets) and `trainingSteps` (the RL steps).

## The recipe

Tell us about:

- The training data and the warm start: which model wrote the first texts, and from what prompt.
- The reward. If a judge model is part of it, tell which one, and what it rewards.
- How you chose the checkpoint.
- If you used NLABench items. Do not train your NLA or choose its checkpoint on them.
