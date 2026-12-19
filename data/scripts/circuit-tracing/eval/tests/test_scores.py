"""Our scorer must reproduce circuit-tracer's compute_graph_scores.

Needs circuit-tracer installed (it is not in requirements.txt): skipped otherwise.
  pytest eval/tests/test_scores.py
CT_GRAPH=<file> also checks a real graph saved with circuit-tracer's Graph.to_pt.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scores import graph_scores, scores_from_circuit_tracer  # noqa: E402

ct_graph = pytest.importorskip("circuit_tracer.graph")


def random_graph(seed: int, n_features=40, n_tokens=5, n_layers=3, n_logits=4):
    """A random acyclic graph in circuit-tracer's node layout [features, errors, tokens, logits]."""
    g = torch.Generator().manual_seed(seed)
    n_err = n_tokens * n_layers
    size = n_features + n_err + n_tokens + n_logits
    # Topological order: tokens and errors (sources), then features in index order, then logits.
    order = torch.empty(size)
    order[n_features : n_features + n_err + n_tokens] = -1
    order[:n_features] = torch.arange(n_features, dtype=torch.float)
    order[n_features + n_err + n_tokens :] = n_features
    allowed = order[None, :] < order[:, None]
    dense = torch.randn(size, size, generator=g) * (torch.rand(size, size, generator=g) < 0.4)
    adj = dense * allowed
    probs = torch.softmax(torch.randn(n_logits, generator=g), 0)
    # compute_graph_scores only reads these fields, so a plain namespace stands in for a Graph.
    graph = SimpleNamespace(
        input_tokens=torch.arange(n_tokens),
        adjacency_matrix=adj,
        cfg=SimpleNamespace(n_layers=n_layers),
        selected_features=torch.arange(n_features),
        logit_targets=list(range(n_logits)),
        logit_probabilities=probs,
    )
    return graph


@pytest.mark.parametrize("seed", range(5))
def test_matches_circuit_tracer_on_random_graphs(seed):
    graph = random_graph(seed)
    rs, cs = ct_graph.compute_graph_scores(graph)
    ours = scores_from_circuit_tracer(graph)
    assert ours.replacement == pytest.approx(rs, rel=1e-5)
    assert ours.completeness == pytest.approx(cs, rel=1e-5)


def test_split_error_kinds_add_up():
    """Splitting the error nodes into two kinds changes neither score, and the shares add up."""
    graph = random_graph(7)
    whole = scores_from_circuit_tracer(graph)
    n_f, n_t, n_l = len(graph.selected_features), len(graph.input_tokens), len(graph.logit_targets)
    size = graph.adjacency_matrix.shape[0]
    idx = torch.arange(size)
    err_end = n_f + n_t * graph.cfg.n_layers
    mid = n_f + (err_end - n_f) // 2
    w = torch.zeros(size)
    w[-n_l:] = graph.logit_probabilities
    split = graph_scores(
        graph.adjacency_matrix,
        w,
        token_mask=(idx >= err_end) & (idx < err_end + n_t),
        error_masks={"mlp": (idx >= n_f) & (idx < mid), "lorsa": (idx >= mid) & (idx < err_end)},
    )
    assert split.replacement == pytest.approx(whole.replacement, rel=1e-6)
    assert split.completeness == pytest.approx(whole.completeness, rel=1e-6)
    assert sum(split.error_share.values()) == pytest.approx(1 - split.replacement, rel=1e-6)


@pytest.mark.skipif(not os.environ.get("CT_GRAPH"), reason="set CT_GRAPH to a saved circuit-tracer graph")
def test_matches_circuit_tracer_on_real_graph():
    graph = ct_graph.Graph.from_pt(os.environ["CT_GRAPH"])
    rs, cs = ct_graph.compute_graph_scores(graph)
    ours = scores_from_circuit_tracer(graph)
    assert ours.replacement == pytest.approx(rs, rel=1e-4)
    assert ours.completeness == pytest.approx(cs, rel=1e-4)
