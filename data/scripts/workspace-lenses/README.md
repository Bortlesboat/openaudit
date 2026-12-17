# Workspace Lens fitting scripts

These scripts fit and score R-Lenses and J++ Lenses on a GPU pod with
[safety-research/jpp_lens](https://github.com/safety-research/jpp_lens), at the commit that
`fit-rlens.sh` pins (`JPP_COMMIT`). The eval harness in `evals/workspace-lenses` runs the same code.

| Script | Purpose |
| --- | --- |
| `fit-rlens.sh` | Set up a pod (`setup`), and fit, convert and score an R-Lens. |
| `fit-jpp.sh` | Fit and score one J++ Lens: grade, router, expert shard, merge, expert weights, eval. |
| `run_queue.sh` | Run `fit-jpp.sh` and the conversion for each row of a queue file (`queue.example.tsv`). |
| `router_chunks.sh` | Fit the router a few layers at a time and join the chunks, for less host RAM. |
| `jpp_cli_gpu.py` | The jpp_lens CLI, with the additions below. Every script runs the CLI through it. |
| `jpp_families.py` | Adds Gemma 2, Gemma 3 and Llama to the jpp_lens RelP rules. |
| `router-ram.patch` | Keeps the router's pooled activations in the model dtype. `fit-rlens.sh setup` applies it. |

## J++ Lenses (2026-12 fits)

```bash
./fit-rlens.sh setup google/gemma-2-9b
./run_queue.sh queue.tsv        # or: ./fit-jpp.sh google/gemma-2-9b gemma-2-9b 96 [<J-Lens path>]
```

The recipe is the paper's, with these settings:

- **Layers:** every block but the final one, which is the target.
- **Prompts:** the router uses the recipe's 1,000 WikiText-103 prompts. The experts use 96, or 64
  for models of 12B and up.
- **Router:** for large models, `ROUTER_CHUNKS=4` fits the router four layer chunks at a time.
  The router is the same (same seed and prompts, each layer fitted on its own) and the pooled
  activations take a quarter of the host RAM. `JPP_ROUTER_ON_GPU=1` runs each layer's PCA and
  k-means on the GPU.

## Temporary additions

The pinned commit cannot fit Gemma 2, Gemma 3 or Llama: its RelP rules raise on their norm and MLP
classes. For those families, `jpp_cli_gpu.py` registers them first (`jpp_families.py`). Their
forwards match classes the rules already cover. `jpp_families.py` also swaps the identity-rule
activation for one with a bit-exact forward and the same backward. Run
`python jpp_families.py` from the jpp_lens checkout to check the forward and coverage on tiny
models. Other models run the recipe as it ships.

`router-ram.patch` stores the router's activations in bf16, not fp32, and concatenates them one
layer at a time. That cuts the router's host RAM to about a quarter and leaves the router
bit-identical.

Both are also open as PRs to jpp_lens:
[#2](https://github.com/safety-research/jpp_lens/pull/2) (model families) and
[#3](https://github.com/safety-research/jpp_lens/pull/3) (router RAM). Once `JPP_COMMIT` includes
them, delete `jpp_families.py`, its hook in `jpp_cli_gpu.py`, `router-ram.patch` and
`apply_router_ram_patch` in `fit-rlens.sh`.
