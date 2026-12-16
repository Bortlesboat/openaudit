# BeFOND

Bernoulli sparse coding without a learned encoder, on SynthSAEBench-16k v2 at width 4,096.

## Summary

We submit BeFOND, a new variant of the Sparse Autoencoders method, on SynthSAEBench-16k v2, a synthetic model whose true features are known. BeFOND has on/off latents and no learned encoder: it infers each code by natural-gradient steps on a free energy, and it learns the decoder and the prior the same way. With the paper's settings, five seeds land at an L0 (the mean number of active latents) of about 25, where their mean match to the true features (MCC) is 0.776, second after Matryoshka BatchTopK at 0.793. Five more seeds with a larger cap on latent magnitudes reach 0.785, but we chose that cap by MCC, which is tuning on the eval, so they are shown and not ranked. The main limit is that BeFOND has SAEs at only this one sparsity, not at the site's default target L0 of 30.

## The idea

BeFOND treats sparse coding as inference in a generative model with binary latents. A latent is either off or on; when it is on, it adds its decoder atom, whose norm is the latent's magnitude. The code of an input is the posterior over latents, found by natural-gradient flow on the variational free energy, and the decoder and the prior logits are learned with natural-gradient updates. See the paper: [Inference and learning in sparse autoencoders as natural gradient flow](https://arxiv.org/abs/2610.07389).

## What we submit

Two groups of five SAEs (seeds 0 to 4), width 4,096, each trained on 194,924 batches of 1,024 (199.6M samples) of our own samples of v2 as shipped (child features scaled by their parent), with BeFOND's fast BF16-product backend. Seed N uses model seed N and data seed N+1.

- **Cap 4** (`code/befond_cap4_seed0.py` to `seed4.py`, `targetL0` 25): the paper's settings, unchanged. These are ranked.
- **Cap 4.5** (`code/befond_cap4p5_seed0.py` to `seed4.py`, no `targetL0`): the decoder-norm cap chosen by MCC (see below). These are shown, not ranked.

Each SAE file names its folder in [chanind/befond-synth-sae-bench-16k-v2](https://huggingface.co/chanind/befond-synth-sae-bench-16k-v2) (commit `bb379983`) and the sha256 of its weights, checks the sha256 of `code/befond_core.py`, and calls its `load()`. The core has the SAE: `encode` runs 100 steps of BeFOND's posterior inference and keeps each latent whose posterior probability is above 0.5, times its atom's norm; `decode` is linear, with unit-norm `W_dec` rows. Beta comes from the training config in the folder's `metadata.json`.

Training code, configs and scripts: [chanind/befond-synthsaebench-v2](https://github.com/chanind/befond-synthsaebench-v2/tree/e472f93ce74cb986b14db8ca49fead2c7ce577b4).

## Results

Every number here is a full harness run (1M samples, torch seed 0, on an NVIDIA L40S): `results.json` (cap 4, seed 0) and `runs/` (the other 16).

| SAEs | targetL0 | MCC, mean ± sd | MCC by seed (0 to 4) | L0 | F1 | explained variance |
|---|---|---|---|---|---|---|
| cap 4 (paper) | 25 | 0.776 ± 0.003 | 0.778, 0.773, 0.778, 0.777, 0.773 | 25.6 | 0.891 | 0.755 |
| cap 4.5 (tuned) | none | 0.785 ± 0.005 | 0.789, 0.785, 0.776, 0.789, 0.787 | 23.4 | 0.921 | 0.756 |

At targetL0 25, the mean MCC over 5 seeds of each other variant is: Matryoshka BatchTopK 0.793, BatchTopK 0.757, JumpReLU 0.753, matching pursuit 0.693, ReLU 0.604. `node submissions/rank.mjs` puts the cap-4 group 2nd of 6 there.

A check of the fast backend: cap 4, seed 0, trained with BeFOND's reference FP32 backend, has MCC 0.775 and L0 25.6 (`runs/cap-4-fp32-seed-0.json`).

## How the settings were chosen

**Cap 4.** Every setting is the recorded seed-0 setting of the d=768 BeFOND run behind the paper's Figure 3 (Section 4.1), in `configs/superposition-paper-seed0.json` of [hadivafaii/BeFOND](https://github.com/hadivafaii/BeFOND/tree/b9fe13b2ed1e866fbde351a4c3d9a7c93d4aec3f); the paper does not print them. They are: learning rate 0.001 with linear decay, beta 1, decoder norm initialized at 2 and clipped at 4, prior logit -8, inference horizon exp-5.5, and 100 inference steps. That run used v1, which has the same true features and no parent scaling; we trained on v2 and chose nothing on it. The target L0 is 25 because these SAEs have an L0 of 25.6 on our own samples (torch seed 20261210).

**Cap 4.5.** The cap bounds each latent's magnitude (every atom ends at the cap), and it sets the L0: a higher cap gives fewer, larger latents. We swept it with one seed each (seed 0) and chose 4.5 by MCC:

| cap | 3.5 | 3.75 | 4 | 4.25 | 4.5 | 5 | 4, beta 1.15 | 4.5, beta 1.15 |
|---|---|---|---|---|---|---|---|---|
| MCC | 0.724 | 0.753 | 0.778 | 0.787 | 0.789 | 0.762 | 0.779 | 0.779 |
| L0 | 29.9 | 27.3 | 25.6 | 24.3 | 23.3 | 20.4 | 25.2 | 22.3 |

MCC compares the decoder with the true features of the eval's synthetic model, so this is tuning on the eval (`recipe.evalItemsUsed` says so), and these SAEs have no `targetL0`. No eval samples were used for training or scoring. Seed 0 at cap 4.5 is the sweep's run; seeds 1 to 4 were trained after the choice, and their mean is 0.784.

## Limits

- One sparsity: there are no SAEs at the other target L0s, so BeFOND does not rank in the site's default view (targetL0 30). The sweep shows that the cap moves the L0 (cap 3.5 gives 29.9, cap 5 gives 20.4), but those are single seeds.
- One width (4,096) and one synthetic model. We did not run SAEBench on language models.
- BeFOND's latents are binary: a code is the posterior probability (above 0.5) times the atom's norm, which is the cap for every atom, so it says little about how strongly a feature is present.

## Files

- `code/befond_core.py`: the SAE code. `code/befond_cap4_seed*.py`, `code/befond_cap4p5_seed*.py`: the 10 artifacts. `code/befond_cap4_fp32_seed0.py`, `code/befond_sweep_*.py`: the runs reported above that are not artifacts.
- `results.json`: cap 4, seed 0. `runs/`: the other cap-4 and cap-4.5 seeds, the FP32 check, and the sweep.
- Weights: [chanind/befond-synth-sae-bench-16k-v2](https://huggingface.co/chanind/befond-synth-sae-bench-16k-v2/tree/bb379983c4aac30a288da75feda01133f12a5a5f) (`cap-4/`, `cap-4.5/`, `cap-4-fp32/`, `sweep/`).
- `research-log.md`: the AI models and tools, the cost and the time.
