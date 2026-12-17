"""Run jpp_lens scripts/jpp_cli.py from the harness root (the current folder).

Two additions to the recipe's CLI:

- JPP_ROUTER_ON_GPU=1 fits the router's PCA and k-means on the GPU, one layer at a time. Each
  layer's fit is the recipe's own, so the router is the same up to GPU float rounding.
- For Gemma 2, Gemma 3 and Llama (read from --hf-model-name), the RelP classes the pinned commit
  does not list are registered first (jpp_families.py). Any other model runs the recipe as it ships.
"""

import dataclasses
import os
import runpy
import sys

from cpu_threads import cap_torch_threads

if sys.argv[1:2] == ["fit-shard"]:
    sys.modules["fla"] = None  # LRP surgery needs the torch GatedDeltaNet path
cap_torch_threads()

if os.environ.get("JPP_ROUTER_ON_GPU") == "1":
    import torch as t
    from workspace_lens.routing import router as routing

    _fit = routing.ActivationRouterCollection.fit

    def _fit_on_gpu(self, activations_L_dict_PN):
        for layer, activations_PN in activations_L_dict_PN.items():
            _fit(self, {layer: activations_PN.cuda()})
            fitted = self.layer_routers_L_dict[layer]
            moved = {
                f.name: getattr(fitted, f.name).cpu()
                for f in dataclasses.fields(fitted)
            }
            self.layer_routers_L_dict[layer] = dataclasses.replace(fitted, **moved)
            t.cuda.empty_cache()

    routing.ActivationRouterCollection.fit = _fit_on_gpu

if "--hf-model-name" in sys.argv:
    import jpp_families

    if (
        jpp_families.model_type(sys.argv[sys.argv.index("--hf-model-name") + 1])
        in jpp_families.FAMILIES
    ):
        jpp_families.register()

sys.argv = ["scripts/jpp_cli.py", *sys.argv[1:]]
runpy.run_path("scripts/jpp_cli.py", run_name="__main__")
