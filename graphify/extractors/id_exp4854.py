"""Temporary switch for the #4854 experiment. Not for merge.

Each candidate fix is the same code path with a different policy. The harness in
``tests/file_id_collision_harness.py`` flips the mode per fixture and scores the
result, so the strategies are compared on the same labels and edges.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

_ALL_SITES = frozenset({"type", "fn", "var", "ns", "alias"})


@dataclass(frozen=True)
class Config:
    sites: frozenset[str] = frozenset()
    salt: str = "hash"          # "hash" | "kind"
    stub_lookup: bool = False   # ensure_named_node finds the salted class
    stub_guard: bool = False    # ensure_symbol_node refuses a file id
    self_edge_filter: bool = False


CONFIGS: dict[str, Config] = {
    # no change
    "S0_baseline": Config(),
    # salt the class/type site only
    "S1_class_only": Config(sites=frozenset({"type"})),
    # salt every declaration site the walk mints from the file stem
    "S2_all_sites": Config(sites=_ALL_SITES),
    # + intra-file references resolve to the salted class
    "S3_plus_lookup": Config(sites=_ALL_SITES, stub_lookup=True),
    # + the cross-file stub minter refuses to mint a file id
    "S4_plus_stub": Config(sites=_ALL_SITES, stub_lookup=True, stub_guard=True),
    # + drop self-contains edges as a backstop
    "S5_plus_selfedge": Config(
        sites=_ALL_SITES, stub_lookup=True, stub_guard=True, self_edge_filter=True
    ),
    # readable salt derived from the declaration kind
    "S6_kind_salt": Config(
        sites=_ALL_SITES, salt="kind", stub_lookup=True, stub_guard=True
    ),
    # the "hide it" fix: self-edge suppression with no identity change
    "S7_hide_only": Config(self_edge_filter=True),
}

CURRENT = os.environ.get("GRAPHIFY_4854_MODE", "S0_baseline")


def set_mode(name: str) -> None:
    global CURRENT
    if name not in CONFIGS:
        raise KeyError(name)
    CURRENT = name


def current() -> Config:
    return CONFIGS[CURRENT]


def salt_decl(nid, name, kind, file_nid, seen_ids, make_id):
    """Return the id a declaration should use. Only a file-id collision salts."""
    cfg = current()
    if kind not in cfg.sites or nid != file_nid:
        return nid
    if cfg.salt == "kind":
        base = make_id(nid, kind)
        i = 2
        while base in seen_ids:
            base = make_id(nid, kind, str(i))
            i += 1
        return base
    digest = hashlib.sha1(
        name.encode("utf-8", "replace"), usedforsecurity=False
    ).hexdigest()[:6]
    return make_id(nid, digest)


def stub_lookup() -> bool:
    return current().stub_lookup


def stub_guard() -> bool:
    return current().stub_guard


def self_edge_filter() -> bool:
    return current().self_edge_filter
