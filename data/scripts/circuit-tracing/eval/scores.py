"""Replacement and completeness scores of an attribution graph.

The same definitions as circuit-tracer's compute_graph_scores (circuit_tracer/graph.py), computed
on the full, unpruned graph, for any set of error nodes: MLP errors, Lorsa (attention) errors, or
both.

The graph is a square adjacency matrix A, A[target, source] = direct effect of source on target.
Edges are normalized by each target's total absolute input (N = |A| / row sum). A node's influence
is its total effect on the logits through all paths: w @ (N + N^2 + ...), where w holds the
probabilities of the target logits.

- Replacement score: of the influence that reaches the logits from the graph's sources (input
  tokens and error nodes), the fraction that starts at tokens. 1.0 means everything goes through
  features.
- Completeness score: the fraction of each node's input that does not come from error nodes,
  averaged over nodes weighted by their influence on the logits (plus the logits themselves).
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

import torch


@dataclass
class GraphScores:
    replacement: float
    completeness: float
    # Influence on the logits that starts at each kind of error node, as a fraction of all
    # influence from tokens and errors (e.g. {"mlp": 0.3, "lorsa": 0.1}).
    error_share: dict[str, float]
    # The same, per error node group when the caller gives finer groups (e.g. per layer).
    error_share_detail: dict[str, float] | None = None
    # Depth profile, when the caller gives each feature node's layer: per layer, the share of all
    # feature influence on the logits held by that layer's features, and the share of the logits'
    # direct input from features that comes from that layer.
    layer_influence: list[float] | None = None
    layer_direct: list[float] | None = None
    # The same as layer_influence over features and error nodes together (node_layer): where the
    # influence sits by layer whether explained or not.
    layer_total: list[float] | None = None


def _influence(n: torch.Tensor, w: torch.Tensor, max_iter: int = 1000) -> torch.Tensor:
    cur = w @ n
    total = cur.clone()
    for _ in range(max_iter):
        if not cur.any():
            return total
        cur = cur @ n
        total += cur
    raise RuntimeError("influence did not converge: the graph has a cycle")


def graph_scores(
    adjacency: torch.Tensor,
    logit_weights: torch.Tensor,
    token_mask: torch.Tensor,
    error_masks: dict[str, torch.Tensor],
    detail_masks: dict[str, torch.Tensor] | None = None,
    constant_mask: torch.Tensor | None = None,
    feature_layer: torch.Tensor | None = None,
    error_layer: torch.Tensor | None = None,
) -> GraphScores:
    """Scores of a graph given as a dense adjacency matrix.

    adjacency: (n, n), [target, source]. logit_weights: (n,), the logit probabilities at the logit
    nodes and 0 elsewhere. token_mask: (n,) bool, the input token (embedding) nodes. error_masks:
    name -> (n,) bool, each kind of error node. constant_mask: (n,) bool, nodes whose output is
    treated as a constant instead (their out-edges are dropped), e.g. the features and errors at
    BOS, as circuit-tracer does. feature_layer: (n,) long, each feature node's layer and -1 for
    other nodes, for the depth profile.
    """
    a = adjacency.abs()
    if constant_mask is not None:
        a = a * (~constant_mask).to(a.dtype)[None, :]
    n = a / a.sum(dim=1, keepdim=True).clamp(min=1e-10)
    influence = _influence(n, logit_weights)
    error_mask = torch.zeros_like(token_mask)
    for m in error_masks.values():
        error_mask |= m
    token_inf = influence[token_mask].sum()
    error_inf = {k: influence[m].sum() for k, m in error_masks.items()}
    source_inf = token_inf + sum(error_inf.values())
    non_error = 1 - n[:, error_mask].sum(dim=-1)
    out_inf = influence + logit_weights
    layer_influence = layer_direct = None
    if feature_layer is not None:
        feat = feature_layer >= 0
        n_layers = int(feature_layer.max()) + 1
        by_layer = torch.zeros(n_layers, device=a.device).index_add_(0, feature_layer[feat], influence[feat])
        layer_influence = (by_layer / by_layer.sum().clamp(min=1e-10)).tolist()
        direct = logit_weights @ n  # each node's share of the logits' direct input, probability-weighted
        by_layer = torch.zeros(n_layers, device=a.device).index_add_(0, feature_layer[feat], direct[feat])
        layer_direct = (by_layer / by_layer.sum().clamp(min=1e-10)).tolist()
    layer_total = None
    if feature_layer is not None and error_layer is not None:
        node_layer = torch.where(feature_layer >= 0, feature_layer, error_layer)
        m = node_layer >= 0
        by_layer = torch.zeros(int(node_layer.max()) + 1, device=a.device).index_add_(0, node_layer[m], influence[m])
        layer_total = (by_layer / by_layer.sum().clamp(min=1e-10)).tolist()
    return GraphScores(
        replacement=float(token_inf / source_inf),
        completeness=float((non_error * out_inf).sum() / out_inf.sum()),
        error_share={k: float(v / source_inf) for k, v in error_inf.items()},
        error_share_detail=(
            {k: float(influence[m].sum() / source_inf) for k, m in detail_masks.items()} if detail_masks else None
        ),
        layer_influence=layer_influence,
        layer_direct=layer_direct,
        layer_total=layer_total,
    )


def scores_from_circuit_tracer(graph: Any, zero_bos: bool = False) -> GraphScores:
    """Scores of a circuit-tracer Graph. Nodes are [features, errors (layer, pos), tokens, logits].

    zero_bos: treat the features and errors at position 0 as constants (circuit-tracer zeroes them
    itself unless its model's zero_positions is emptied). The error share at BOS is reported under
    "bos" either way."""
    n_logits = len(graph.logit_targets)
    n_tokens = len(graph.input_tokens)
    n_features = len(graph.selected_features)
    adj = graph.adjacency_matrix.float()
    size = adj.shape[0]
    error_end = n_features + n_tokens * graph.cfg.n_layers
    idx = torch.arange(size, device=adj.device)
    w = torch.zeros(size, device=adj.device)
    w[-n_logits:] = graph.logit_probabilities.to(adj.device).float()
    error_mask = (idx >= n_features) & (idx < error_end)
    bos = torch.zeros(size, dtype=torch.bool, device=adj.device)
    feat_pos = graph.active_features[graph.selected_features][:, 1].to(adj.device)
    bos[:n_features] = feat_pos == 0
    bos[n_features:error_end] = (torch.arange(error_end - n_features, device=adj.device) % n_tokens) == 0
    feature_layer = torch.full((size,), -1, dtype=torch.long, device=adj.device)
    feature_layer[:n_features] = graph.active_features[graph.selected_features][:, 0].to(adj.device).long()
    error_layer = torch.full((size,), -1, dtype=torch.long, device=adj.device)
    error_layer[n_features:error_end] = torch.arange(error_end - n_features, device=adj.device) // n_tokens
    return graph_scores(
        adj,
        w,
        token_mask=(idx >= error_end) & (idx < error_end + n_tokens),
        error_masks={"mlp": error_mask},
        detail_masks={"bos": error_mask & bos},
        constant_mask=bos if zero_bos else None,
        feature_layer=feature_layer,
        error_layer=error_layer,
    )


def error_kind(key: str) -> str:
    """Name an error node of a llamascopium graph by the hook it corrects."""
    return "lorsa" if ".hook_attn_out" in key or ".attn." in key else "mlp"


def scores_from_attribution(ar: Any, zero_bos: bool = False) -> GraphScores:
    """Scores of a llamascopium AttributionResult (unpruned).

    Its matrix has rows = logits + collected features and columns = embeddings + error nodes +
    collected features. We lay the nodes out as [features, errors, tokens, logits].

    zero_bos: treat the features and errors at position 0 (BOS) as constants, as circuit-tracer
    does: their out-edges are dropped, so the BOS MLP (and attention) output is neither explained
    by features nor counted as error. The error share at BOS is reported under "bos" either way.
    """
    att = ar.attribution
    rows, cols = att.dimensions
    logits = rows.filter_keys(lambda k: k == "logits")
    feats = rows.filter_keys(lambda k: k != "logits")
    tokens = cols.filter_keys(lambda k: k == "hook_embed")
    errors = cols.filter_keys(lambda k: k.endswith(".error"))
    sources = feats + errors + tokens
    targets = feats + logits
    sub = att[targets, sources].data.float()

    nf, ne, nt, nl = len(feats), len(errors), len(tokens), len(logits)
    size = nf + ne + nt + nl
    adj = torch.zeros(size, size, device=sub.device)
    adj[:nf, : nf + ne + nt] = sub[:nf]
    adj[nf + ne + nt :, : nf + ne + nt] = sub[nf:]

    w = torch.zeros(size, device=sub.device)
    w[nf + ne + nt :] = ar.probs.to(sub.device).float()
    idx = torch.arange(size, device=sub.device)
    token_mask = (idx >= nf + ne) & (idx < nf + ne + nt)

    # One mask per kind of error node, from each error node's key.
    kinds = [error_kind(info.key) for info in errors.node_infos for _ in range(len(info.indices))]
    error_masks: dict[str, torch.Tensor] = {}
    for kind in sorted(set(kinds)):
        m = torch.zeros(size, dtype=torch.bool, device=sub.device)
        m[nf : nf + ne] = torch.tensor([k == kind for k in kinds], device=sub.device)
        error_masks[kind] = m
    # Finer groups: one per error node key, e.g. "blocks.3.hook_mlp_out.error".
    keys = [info.key for info in errors.node_infos for _ in range(len(info.indices))]
    detail: dict[str, torch.Tensor] = {}
    for key in dict.fromkeys(keys):
        m = torch.zeros(size, dtype=torch.bool, device=sub.device)
        m[nf : nf + ne] = torch.tensor([k == key for k in keys], device=sub.device)
        detail[key] = m
    # Position of each feature and error node (the first index column is the position).
    pos = torch.cat([info.indices[:, 0] for info in list(feats.node_infos) + list(errors.node_infos)]).to(sub.device)
    bos = torch.zeros(size, dtype=torch.bool, device=sub.device)
    bos[: nf + ne] = pos == 0
    all_errors = torch.zeros(size, dtype=torch.bool, device=sub.device)
    all_errors[nf : nf + ne] = True
    detail["bos"] = all_errors & bos
    # Each feature node's layer, from its key (e.g. "blocks.12.ln2.hook_normalized"; for a CLT, the
    # layer it reads from).
    layers = [feature_key_layer(info.key) for info in feats.node_infos for _ in range(len(info.indices))]
    feature_layer = torch.full((size,), -1, dtype=torch.long, device=sub.device)
    feature_layer[:nf] = torch.tensor(layers, dtype=torch.long, device=sub.device)
    elayers = [feature_key_layer(info.key) for info in errors.node_infos for _ in range(len(info.indices))]
    error_layer = torch.full((size,), -1, dtype=torch.long, device=sub.device)
    error_layer[nf : nf + ne] = torch.tensor(elayers, dtype=torch.long, device=sub.device)
    return graph_scores(adj, w, token_mask, error_masks, detail, constant_mask=bos if zero_bos else None,
                        feature_layer=feature_layer, error_layer=error_layer)


def feature_key_layer(key: str) -> int:
    """The layer in a llamascopium node key such as "blocks.12.ln2.hook_normalized"."""
    m = re.search(r"(?:blocks|layers)\.(\d+)\.", key)
    if m is None:
        raise ValueError(f"no layer in node key {key!r}")
    return int(m.group(1))
