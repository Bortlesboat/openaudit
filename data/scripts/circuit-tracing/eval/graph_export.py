"""Prune an attribution graph and write it in Neuronpedia's graph JSON format (gzipped).

The format and pruning are those of Neuronpedia's CRM graph server
(apps/graph/neuronpedia_graph/format_converter.py in hijohnnylin/neuronpedia, Apache 2.0), cut down
to the node kinds our replacements make: input tokens, features, MLP errors (and attention errors
with `+attnerr`), and logits. Every replacement's features are written as transcoder features, so
the viewer treats PLT, skip PLT, CLT and neuron features the same way.
"""

from __future__ import annotations

import gzip
import json
import re
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any

import torch
from llamascopium.circuits.attribution import AttributionResult, prune_attribution

# Neuronpedia's defaults for CRM graphs.
NODE_THRESHOLD = 0.8
EDGE_THRESHOLD = 0.98
FEATURE_TYPE = "cross layer transcoder"


def cantor_pair(layer: int, index: int) -> int:
    return ((layer + index) * (layer + index + 1)) // 2 + index


def _layer(key: str) -> int:
    m = re.search(r"blocks\.(\d+)\.", key)
    return int(m.group(1)) if m else 0


def _influence(entries: list[dict[str, Any]], links: list[dict[str, Any]]) -> list[float]:
    """Each node's cumulative influence fraction on the logits, as circuit-tracer writes it: the
    most influential node gets the smallest value. The viewer's slider keeps nodes at or below it."""
    n = len(entries)
    if n == 0:
        return []
    idx = {e["node_id"]: i for i, e in enumerate(entries)}
    adj = torch.zeros(n, n)
    for link in links:
        adj[idx[link["target"]], idx[link["source"]]] = link["weight"]
    norm = adj.abs()
    norm = norm / norm.sum(dim=1, keepdim=True).clamp(min=1e-10)
    w = torch.tensor([e.get("token_prob", 0.0) for e in entries])
    cur = w @ norm
    total = cur.clone()
    for _ in range(1000):
        if not cur.any():
            break
        cur = cur @ norm
        total += cur
    scores, order = torch.sort(total, descending=True)
    s = scores.sum()
    cum = torch.cumsum(scores, dim=0) / s if s > 0 else torch.zeros_like(scores)
    out = torch.zeros_like(total)
    out[order] = cum
    return out.tolist()


def to_neuronpedia(
    ar: AttributionResult,
    *,
    slug: str,
    scan: str,
    prompt: str,
    n_layers: int,
    node_threshold: float = NODE_THRESHOLD,
    edge_threshold: float = EDGE_THRESHOLD,
    generation_settings: dict[str, Any] | None = None,
    replacement: str | None = None,
    source_set: str | None = None,
) -> dict[str, Any]:
    """The pruned graph of one attribution, as a Neuronpedia graph document."""
    pruned = prune_attribution(ar.attribution, ar.probs, node_threshold=node_threshold, edge_threshold=edge_threshold)
    logit_token = dict(zip(ar.logit_token_ids, ar.logit_tokens))
    logit_prob = {tid: float(p.item()) for tid, p in zip(ar.logit_token_ids, ar.probs)}
    weights, (targets, sources) = pruned.nonzero()
    nodes = (sources + targets).unique()
    acts = ar.activations[nodes].data

    def make_node(key: str, ix: list[int], act: float) -> dict[str, Any]:
        if key == "hook_embed":
            pos = ix[0]
            tok = ar.prompt_tokens[pos]
            nid = f"E_{int(ar.prompt_token_ids[pos])}_{pos}"
            return {"node_id": nid, "jsNodeId": nid, "feature": None, "feature_type": "embedding", "layer": "E",
                    "ctx_idx": pos, "clerp": f'Emb: "{tok}"', "token": tok, "activation": None}
        if key == "logits":
            vocab, pos = ix[0], len(ar.prompt_token_ids) - 1
            tok, p = logit_token.get(vocab, "?"), logit_prob.get(vocab, 0.0)
            nid = f"{n_layers}_{vocab}_{pos}"
            return {"node_id": nid, "jsNodeId": nid, "feature": vocab, "feature_type": "logit", "layer": n_layers,
                    "ctx_idx": pos, "clerp": f'Logit "{tok}" (p={p:.3f})', "token_prob": p, "token": tok,
                    "activation": None}
        if key.endswith(".error"):
            layer, pos = _layer(key), ix[0]
            attn = "attn" in key
            prefix = "attn" if attn else "mlp"
            nid = f"{layer}_error_{prefix}_{pos}"
            return {"node_id": nid, "jsNodeId": nid, "feature": None,
                    "feature_type": "lorsa error" if attn else "mlp reconstruction error", "layer": layer,
                    "ctx_idx": pos, "clerp": f'Err: {prefix} "{ar.prompt_tokens[pos]}"', "activation": None}
        if key.endswith(".sae.hook_feature_acts"):
            layer, pos, feat = _layer(key), ix[0], ix[1]
            nid = f"{layer}_{FEATURE_TYPE[:3]}_{feat}_{pos}"
            return {"node_id": nid, "jsNodeId": nid, "feature": cantor_pair(layer, feat), "feature_type": FEATURE_TYPE,
                    "layer": layer, "ctx_idx": pos, "clerp": f"L{layer} F{feat}", "activation": act}
        raise ValueError(f"unexpected graph node {key}")

    entries = [make_node(str(ni.key), ni.indices[0].tolist(), float(a)) for ni, a in zip(nodes, acts)]
    ids = [e["node_id"] for e in entries]
    links = [
        {"source": ids[s], "target": ids[t], "weight": float(w)}
        for w, s, t in zip(weights.tolist(), nodes.nodes_to_offsets(sources).tolist(),
                           nodes.nodes_to_offsets(targets).tolist())
    ]
    for e, score in zip(entries, _influence(entries, links)):
        e["influence"] = score

    info: dict[str, Any] = {
        "generator": {
            "name": "llamascopium (CRM) by OpenMOSS",
            "version": pkg_version("llamascopium"),
            "url": "https://github.com/OpenMOSS/Language-Model-SAEs",
        },
    }
    if replacement:
        info["replacement"] = replacement
    metadata: dict[str, Any] = {
        "slug": slug,
        "scan": scan,
        "prompt": prompt,
        "prompt_tokens": ar.prompt_tokens,
        "schema_version": 1,
        "node_threshold": node_threshold,
        "info": info,
        "pruning_settings": {"node_threshold": node_threshold, "edge_threshold": edge_threshold},
    }
    if source_set:
        metadata["feature_details"] = {"neuronpedia_source_set": source_set}
    if generation_settings:
        metadata["generation_settings"] = generation_settings
    return {"metadata": metadata, "qParams": {}, "nodes": entries, "links": links}


def write_graph(doc: dict[str, Any], path: Path) -> int:
    """Write the document gzipped; returns the file size in bytes."""
    data = gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), compresslevel=6)
    path.write_bytes(data)
    return len(data)
