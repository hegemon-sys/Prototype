"""Executor: run the SimPy model across replications (VKR 2.5.3, Stage 5).

One independent SimPy environment per replication; the numpy RNG is seeded
with `scenario.seed + replication` so the output is deterministic for a
given (model, scenario, seed).
"""

from __future__ import annotations

import numpy as np
import simpy

from .instantiator import SimulationContext, TraceRecord, instantiate
from .model.abstract import AbstractModel


def run(model: AbstractModel) -> list[TraceRecord]:
    """Execute all replications of the active scenario. Returns a flat trace."""
    scenario = model.scenario
    if scenario is None:
        raise ValueError("Model has no scenario attached — call map_to_abstract with a scenario_id")

    all_traces: list[TraceRecord] = []
    for rep in range(scenario.replications):
        env = simpy.Environment()
        rng = np.random.default_rng(scenario.seed + rep)
        ctx = instantiate(model, env, rng, replication=rep)
        if scenario.run_mode == "horizon":
            env.run(until=scenario.duration)
        else:
            if ctx.completion_event is None:
                raise RuntimeError("Simulation completion event is not configured")
            env.run(until=ctx.completion_event)
        # Filter out traces produced during warm-up.
        for tr in ctx.trace:
            if tr.start_time >= scenario.warmup:
                all_traces.append(tr)
    return all_traces
