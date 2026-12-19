"""Make a real circuit-tracer graph for test_scores.py (CT_GRAPH). Run in a venv with circuit-tracer.

Uses circuit-tracer's "gemma" transcoder set for Gemma 2 2B only as a test fixture.
  python eval/tests/make_ct_graph.py runs/ct-graph.pt
"""

import sys

import torch
from circuit_tracer import ReplacementModel, attribute

out = sys.argv[1]
model = ReplacementModel.from_pretrained("google/gemma-2-2b", "gemma", dtype=torch.bfloat16)
graph = attribute("The capital of the state containing Dallas is", model, max_n_logits=10, batch_size=64,
                  max_feature_nodes=4096)
graph.to_pt(out)
print("saved", out)
