# Circuit tracing: training replacement layers

`train.py` trains the replacement layers that attribution graphs are built from, with the vendored
llamascopium (`vendor/`, see `vendor/README.md`). Each variant has a config in `configs/`:

- `plt-topk-gemma-2-2b.yaml`: per-layer transcoders on all 26 layers of Gemma 2 2B, 500M tokens.
- `plt-topk-gemma-2-2b-pilot.yaml`: the same with 50M tokens, to measure speed and memory.
- `skip-plt-topk-gemma-2-2b.yaml`: skip transcoders, per-layer transcoders plus a dense linear skip
  connection from input to output (`variants.SkipTranscoder`, our subclass outside `vendor/`).
- `lorsa-topk-gemma-2-2b.yaml`: Lorsa (low-rank sparse attention, llamascopium) on all 26 attention
  layers, reading `blocks.L.ln1.hook_normalized` and writing `blocks.L.hook_attn_out`. It trains on
  whole context windows instead of shuffled tokens, since attention needs them. Query/key heads
  start as copies of the model's (64 per layer, 8 per model head). See `variants.lorsa_config` for
  how Gemma 2's attention maps onto Lorsa. Experimental: Lorsa is not part of the published
  Replacement Model Fidelity eval.

The neuron baseline (`eval/neurons.py`) needs no training; its optional linear correction is fit by
`eval/fit_neuron_correction.py`.

Every variant uses the same settings where they apply, so that they compare fairly. We do not copy settings from
reference transcoders (Gemma Scope, the circuit-tracer CLTs):

- Input hook `blocks.L.ln2.hook_normalized` and output hook `blocks.L.hook_mlp_out`, for every
  MLP replacement, cross-layer transcoders included.
- 16,384 features per layer.
- TopK with k=64 on every layer.

Activations come from the model on the fly, from monology/pile-uncopyrighted in packed 1024-token
contexts. BOS tokens are not trained on. All layers train in one run on the same batches.

Speed settings in the configs, each checked on an RTX 5090 to train the same (same explained
variance per layer at 2M tokens): training metrics on every 50th step only (`metrics_every`), fused
Adam (`fused_adam`), and a compiled `encode` (`compile_encode`, which fuses its elementwise ops).
Together about 1.8x faster training steps than the pilot's settings. `--profile-at N` prints the top
GPU ops of three steps.

## Run on a GPU pod

An H100 80 GB fits all 26 layers of the 16k configs (the pilot peaked at 73.5 GiB). Gemma 2 2B is gated on Hugging Face: set
`HF_TOKEN` to a token that has accepted its license.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh && source $HOME/.local/bin/env
cd circuit-tracing && ./setup.sh
.venv/bin/python train.py --config configs/plt-topk-gemma-2-2b-pilot.yaml --dry-run
.venv/bin/python train.py --config configs/plt-topk-gemma-2-2b-pilot.yaml --out runs/pilot 2>&1 | tee runs/pilot.log
```

The run writes `layer_XX/` (weights with the activation scale folded in, and config),
`metrics.jsonl` (per-layer training metrics), `config.json` and `summary.json` (tokens/sec split into
activation generation and training steps, peak GPU memory, wall time, final explained variance and
L0, and the time 500M tokens would take).

## Eval

`eval/` builds attribution graphs with each replacement and scores them: see `eval/README.md`.
