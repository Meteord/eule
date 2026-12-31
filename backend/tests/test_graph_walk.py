from __future__ import annotations

import os
from typing import Any, cast

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.search.graph_models import DEFAULT_EDGE_WEIGHTS
from app.search.walk import (
    GraphWalkService,
    WalkConfig,
    WalkSeed,
)
from tests.graph_fakes import FakeGraphRepository, make_graph_node


def _node(node_type, node_id, **kwargs):
    return make_graph_node(node_type, node_id, **kwargs)


def test_walk_applies_weights_decay_and_deterministic_ordering() -> None:
    repository = FakeGraphRepository()
    seed = repository.add_node(_node("Paper", "p-a", label="Seed"))
    cited = repository.add_node(_node("Paper", "p-b", label="Cited"))
    category = repository.add_node(_node("Paper", "p-c", label="Same category"))
    repository.add_edge(seed, cited, "CITES_FORWARD", detail=None)
    repository.add_edge(seed, category, "SHARED_CATEGORY", detail="Retrieval")

    config = WalkConfig(
        max_hops=1,
        node_budget=10,
        decay=0.5,
        edge_weights={"CITES_FORWARD": 1.0, "SHARED_CATEGORY": 0.3},
    )
    service = GraphWalkService(repository=repository, config=config)
    result = service.walk([WalkSeed("Paper", "p-a")])

    assert [(item.node.key, item.depth) for item in result.nodes] == [
        (("Paper", "p-a"), 0),
        (("Paper", "p-b"), 1),
        (("Paper", "p-c"), 1),
    ]
    assert result.nodes[0].score == pytest.approx(1.0)
    assert result.nodes[0].reason == "anchor"
    assert result.nodes[0].path == ()
    assert result.nodes[1].score == pytest.approx(0.5)
    assert result.nodes[1].path[0].edge_type == "CITES_FORWARD"
    assert result.nodes[1].reason == "cites"
    assert result.nodes[2].score == pytest.approx(0.15)
    assert result.nodes[2].path[0].detail == "Retrieval"
    assert result.nodes[2].reason == "shared category: Retrieval"
    assert config.weight_for("IN_CATEGORY") == DEFAULT_EDGE_WEIGHTS["IN_CATEGORY"]


def test_walk_respects_hops_cycles_budget_and_extra_multi_hop_decay() -> None:
    repository = FakeGraphRepository()
    a = repository.add_node(_node("Paper", "a"))
    b = repository.add_node(_node("Paper", "b"))
    c = repository.add_node(_node("Paper", "c"))
    repository.add_edge(a, b, "CITES_FORWARD")
    repository.add_edge(b, c, "CITES_FORWARD")
    repository.add_edge(c, a, "CITES_FORWARD")

    service = GraphWalkService(
        repository=repository,
        config=WalkConfig(max_hops=3, node_budget=10, decay=0.5),
    )
    result = service.walk([WalkSeed("Paper", "a", weight=1.0)])

    by_key = {item.node.key: item for item in result.nodes}
    assert set(by_key) == {("Paper", "a"), ("Paper", "b"), ("Paper", "c")}
    assert by_key[("Paper", "a")].depth == 0
    assert by_key[("Paper", "b")].score == pytest.approx(0.5)
    assert by_key[("Paper", "c")].score == pytest.approx(0.25)
    assert [step.edge_type for step in by_key[("Paper", "c")].path] == [
        "CITES_FORWARD",
        "CITES_FORWARD",
    ]
    assert len(by_key[("Paper", "c")].path) == 2

    limited_hops = service.walk([WalkSeed("Paper", "a")], max_hops=1)
    assert {item.node.key for item in limited_hops.nodes} == {
        ("Paper", "a"),
        ("Paper", "b"),
    }
    limited_budget = service.walk([WalkSeed("Paper", "a")], max_hops=3, node_budget=2)
    assert len(limited_budget.nodes) == 2
    assert {item.node.key for item in limited_budget.nodes} == {
        ("Paper", "a"),
        ("Paper", "b"),
    }


def test_walk_is_deterministic_under_shuffled_edges_and_ties() -> None:
    first = FakeGraphRepository()
    seed = first.add_node(_node("Paper", "seed"))
    z = first.add_node(_node("Paper", "z"))
    b = first.add_node(_node("Paper", "b"))
    first.add_edge(seed, z, "CITES_FORWARD")
    first.add_edge(seed, b, "CITES_FORWARD")
    second = FakeGraphRepository()
    seed2 = second.add_node(_node("Paper", "seed"))
    second.add_node(_node("Paper", "z"))
    second.add_node(_node("Paper", "b"))
    second.add_edge(seed2, second.nodes[("Paper", "b")], "CITES_FORWARD")
    second.add_edge(seed2, second.nodes[("Paper", "z")], "CITES_FORWARD")

    one = GraphWalkService(repository=first).walk([WalkSeed("Paper", "seed")])
    two = GraphWalkService(repository=second).walk([WalkSeed("Paper", "seed")])

    assert [item.node.id for item in one.nodes] == ["seed", "b", "z"]
    assert one == two


def test_walk_deduplicates_seeds_and_skips_missing_or_invalid_nodes() -> None:
    repository = FakeGraphRepository()
    repository.add_node(_node("Paper", "present"))
    bad_target = _node("Chunk", "chunk-1")
    repository.add_edge(repository.nodes[("Paper", "present")], bad_target, "CITES_FORWARD")
    service = GraphWalkService(repository=repository)

    result = service.walk(
        [
            WalkSeed("Paper", "missing"),
            WalkSeed("Paper", "present", weight=0.5, reason="first"),
            WalkSeed("Paper", "present", weight=0.8, reason="stronger"),
            WalkSeed("Paper", "ignored-zero", weight=0),
        ]
    )

    assert [(item.node.key, item.score, item.reason) for item in result.nodes] == [
        (("Paper", "present"), 0.8, "stronger"),
    ]
    assert service.walk([]).nodes == ()
    with pytest.raises(ValueError, match="Unknown walk node type"):
        service.walk([WalkSeed(node_type=cast(Any, "Chunk"), node_id="c")])


def test_walk_applies_edge_factor_and_skips_zero_weights() -> None:
    repository = FakeGraphRepository()
    a = repository.add_node(_node("Paper", "a"))
    b = repository.add_node(_node("Paper", "b"))
    c = repository.add_node(_node("Paper", "c"))
    repository.add_edge(a, b, "VECTOR_KNN", factor=0.75, detail="similarity 0.750")
    repository.add_edge(a, c, "RATED", factor=1.0)

    config = WalkConfig(max_hops=1, decay=1.0, edge_weights={"RATED": 0.0})
    result = GraphWalkService(repository=repository, config=config).walk([WalkSeed("Paper", "a")])
    by_key = {item.node.key: item for item in result.nodes}

    assert by_key[("Paper", "b")].score == pytest.approx(0.75 * 0.45)
    assert ("Paper", "c") not in by_key


def test_walk_config_and_settings_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.upper().startswith("EULE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EULE_NEO4J_PASSWORD", "secret")

    defaults = Settings(_env_file=None)
    assert defaults.graph_walk_max_hops == 3
    assert defaults.graph_walk_max_nodes == 30
    assert defaults.graph_walk_decay == 0.7
    assert defaults.graph_walk_edge_weights == {}

    monkeypatch.setenv("EULE_GRAPH_WALK_MAX_HOPS", "2")
    monkeypatch.setenv("EULE_GRAPH_WALK_MAX_NODES", "12")
    monkeypatch.setenv("EULE_GRAPH_WALK_DECAY", "0.5")
    monkeypatch.setenv("EULE_GRAPH_WALK_EDGE_WEIGHTS", '{"CITES_FORWARD": 0.8, "RATED": 0}')
    configured = Settings(_env_file=None)
    assert configured.graph_walk_max_hops == 2
    assert configured.graph_walk_max_nodes == 12
    assert configured.graph_walk_decay == 0.5
    assert configured.graph_walk_edge_weights == {"CITES_FORWARD": 0.8, "RATED": 0.0}

    config = WalkConfig.from_settings(configured)
    assert config.max_hops == 2
    assert config.node_budget == 12
    assert config.decay == 0.5
    assert config.weight_for("CITES_FORWARD") == 0.8
    assert config.weight_for("RATED") == 0.0

    for bad_env in (
        '{"UNKNOWN_EDGE": 1.0}',
        '{"CITES_FORWARD": -1}',
        "not-json",
        "[]",
    ):
        monkeypatch.setenv("EULE_GRAPH_WALK_EDGE_WEIGHTS", bad_env)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)

    invalid_factories = (
        lambda: WalkConfig(max_hops=0),
        lambda: WalkConfig(max_hops=11),
        lambda: WalkConfig(node_budget=0),
        lambda: WalkConfig(decay=0),
        lambda: WalkConfig(decay=1.5),
        lambda: WalkConfig(vector_k=0),
        lambda: WalkConfig(vector_min_similarity=2),
        lambda: WalkConfig(edge_weights={"UNKNOWN": 1.0}),
    )
    for factory in invalid_factories:
        with pytest.raises(ValueError):
            factory()
