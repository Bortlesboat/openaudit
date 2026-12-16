# Submit a sparse autoencoder

This folder has the template of an SAE submission. First read the general steps in [`submissions/README.md`](../../../submissions/README.md).

## Models

Submit the SAEs that the site needs to rank your variant on each subject model that you ran (see [How we rank](#how-we-rank)). You do not need all the models: one model is enough.

- `decoderesearch/synth-sae-bench-16k-v2`: the SynthSAEBench-16k synthetic model. It needs the `synth-sae-bench-16k` eval.
- `google/gemma-2-2b` (layer 12) or `EleutherAI/pythia-160m-deduped` (layer 8): SAEBench. These need core, sparse probing, absorption, SCR and TPP. RAVEL, unlearning and autointerp are optional.

## How we rank

The site compares SAEs at matched settings, so one SAE is often not enough to rank. `node submissions/check.mjs` warns when an SAE would not rank, and `node submissions/rank.mjs submissions/sparse-autoencoders/<variant>` shows where your SAEs would rank and why some would not.

- SynthSAEBench: each variant trains at `targetL0` 15, 20, 25, 30, 35, 40 and 45, with 5 seeds (0 to 4) at each: 35 SAEs. The site ranks the mean over the seeds at one `targetL0`: 30 by default, and a reader can pick another. Give each SAE its `targetL0` and `seed`. Keep the other params as the others have them (`width` 4096, `trainingSamples` 200M): the site groups the SAEs by the first param that differs. An SAE with no `targetL0` shows on the site, but is not ranked.
- SAEBench: the site ranks at a matched L0 (40, 80, 160 or 320; 80 by default), on straight lines between your SAEs on a log scale of L0, at one width (16384 by default). Give SAEs of one width with L0s on both sides of each target, as the others do (6 at each width).
- If your SAE has no direct L0 setting (a penalty, a prior or a norm sets its sparsity), choose the setting that lands near each target by its measured L0 on your own samples, and give that target as `targetL0`. Say how in `recipe.selection`.
- Each SAE is its own file, with its own full run of the harness. Put the `results.json` of one in the folder, and of each other in `runs/` (for example `runs/targetL0-25-seed-1.json`). `check.mjs` matches each run to its SAE by the file's sha256.

## Choosing settings

On SynthSAEBench, MCC, F1, precision, recall and uniqueness compare the SAE with the true features of the synthetic model. Choosing a setting by them (an L0 setting, a norm, a learning rate) is tuning on the eval, even on your own samples of the same model. Choose by L0, explained variance or reconstruction loss. On SAEBench, choose on the training data, not on the eval tasks.

## Steps

1. Plan the SAEs that you need (see [How we rank](#how-we-rank)), and their cost.
2. Run the harness on each SAE. See [`../README.md`](../README.md). Do not use `--smoke` or `--samples`.
3. Put the weights of each SAE on Hugging Face, also each SAE behind a number in your README. The SAE file must load them at a fixed commit, as safetensors or with `torch.load(..., weights_only=True)`.
4. Copy `submission.json` to `submissions/sparse-autoencoders/<variant>/` and fill it in. Copy the harness's `results.json` of one SAE into the same folder, and the others into `runs/`. Put each SAE file and its tests (`code/tests/test_<name>.py`) in `code/` in that folder.
5. Run `node submissions/check.mjs` and `node submissions/rank.mjs submissions/sparse-autoencoders/<variant>`. Then open a pull request.

## submission.json

The general fields are in `submissions/README.md`. For an SAE:

- `artifacts`: one entry for each SAE, on each subject model. `path` is the file in `code/`, and `sha256` is the output of `sha256sum code/my_sae.py`. SAEs on the same model are told apart by their params (`targetL0` and `seed`).
- `artifacts[].params`: `width`, `targetL0`, `trainData`, `trainingTokens` or `trainingSamples`, `batchSize`, `learningRate`, `seed`, `dtype`, `normalizeActivations` and `prependBos`. Give the ones that apply.

Each SAE needs a full run, with the same sha256: in `results.json`, or in a file of `runs/`.

## The recipe

Tell us about:

- The architecture, and what is new in it.
- The training data, and how much of it.
- How you chose the settings (width, L0, learning rate), on which data, and by which metric (see [Choosing settings](#choosing-settings)). When you say that a setting is a paper's, cite its table or section.
- The script that trains the SAE.
