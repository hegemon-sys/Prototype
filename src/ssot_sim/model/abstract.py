"""Abstract DES model (VKR 2.5.3) — platform-independent.

Five entity types: Activity, RoutingPoint, ArrivalSource, Resource,
SignalEvent. This module has NO SimPy import — the instantiator is the
only place the abstract model meets the concrete DES engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


DistributionKind = Literal[
    "deterministic", "normal", "uniform", "triangular",
    "exponential", "lognormal", "poisson",
]


@dataclass(frozen=True)
class Distribution:
    kind: DistributionKind
    params: dict[str, float]

    def sample(self, rng) -> float:
        p = self.params
        if self.kind == "deterministic":
            return float(p.get("value", p.get("mean", 0.0)))
        if self.kind == "normal":
            return max(0.0, float(rng.normal(p["mean"], p.get("stddev", 0.0))))
        if self.kind == "uniform":
            return float(rng.uniform(p["min"], p["max"]))
        if self.kind == "triangular":
            return float(rng.triangular(p["min"], p.get("mode", (p["min"] + p["max"]) / 2), p["max"]))
        if self.kind == "exponential":
            mean = p.get("mean") or (1.0 / p["rate"])
            return float(rng.exponential(mean))
        if self.kind == "lognormal":
            return float(rng.lognormal(p["mean"], p.get("stddev", 1.0)))
        if self.kind == "poisson":
            return float(rng.poisson(p["mean"]))
        raise ValueError(f"Unknown distribution kind: {self.kind}")


@dataclass
class AbstractActivity:
    id: str
    name: str
    type: str
    duration: Distribution
    resource_id: str | None = None
    priority: int | None = None
    multi_instance: bool = False
    mi_sequential: bool = True
    mi_cardinality: int = 1
    loop_max: int = 1


@dataclass
class AbstractRoutingPoint:
    id: str
    name: str
    kind: Literal["exclusive", "parallel", "inclusive"]
    direction: Literal["split", "join"]
    or_join_activation: str | None = None


@dataclass
class AbstractArrivalSource:
    id: str
    name: str
    interarrival: Distribution


@dataclass
class AbstractResource:
    id: str
    name: str
    capacity: int
    policy: Literal["fifo", "priority", "lifo"] = "fifo"


@dataclass
class AbstractSignalEvent:
    id: str
    name: str
    kind: Literal["timer", "message", "signal"]
    interrupting: bool = True
    attached_to: str | None = None
    duration: Distribution | None = None


@dataclass
class AbstractDocument:
    id: str
    name: str
    kind: str
    object_ref: str | None = None
    source_activity: str | None = None
    target_activity: str | None = None


@dataclass
class AbstractManualAction:
    activity_id: str
    activity_name: str
    lane_id: str | None = None
    resource_ref: str | None = None


@dataclass
class AbstractModel:
    activities: dict[str, AbstractActivity] = field(default_factory=dict)
    routing_points: dict[str, AbstractRoutingPoint] = field(default_factory=dict)
    arrival_sources: dict[str, AbstractArrivalSource] = field(default_factory=dict)
    resources: dict[str, AbstractResource] = field(default_factory=dict)
    signal_events: dict[str, AbstractSignalEvent] = field(default_factory=dict)
    documents: dict[str, AbstractDocument] = field(default_factory=dict)
    manual_actions: dict[str, AbstractManualAction] = field(default_factory=dict)
    # Edges as (source_id, target_id, probability|None, condition|None, is_default).
    edges: list[tuple[str, str, float | None, str | None, bool]] = field(default_factory=list)
    end_nodes: set[str] = field(default_factory=set)
    # Scenario selected for this model instance.
    scenario: "ScenarioConfig | None" = None

    def successors(self, node_id: str) -> list[tuple[str, float | None, str | None, bool]]:
        return [(t, p, c, d) for s, t, p, c, d in self.edges if s == node_id]

    def predecessors(self, node_id: str) -> list[str]:
        return [s for s, t, _, _, _ in self.edges if t == node_id]

    def all_node_ids(self) -> set[str]:
        ids = set()
        ids.update(self.activities)
        ids.update(self.routing_points)
        ids.update(self.arrival_sources)
        ids.update(self.signal_events)
        ids.update(self.end_nodes)
        return ids


@dataclass
class ScenarioConfig:
    id: str
    name: str
    duration: float
    seed: int
    replications: int
    warmup: float = 0.0
    run_mode: Literal["horizon", "ncases", "throughput_until_n"] = "horizon"
    target_cases: int | None = None
