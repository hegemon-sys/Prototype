"""Tabular representation of a BPMN+BPSim artifact (VKR 2.5.2).

Six interrelated pandas tables linked by element ids. This is the output
of the parser and the input of the validator and the mapper.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd


ACTIVITY_COLUMNS = [
    "id", "name", "type", "lane_id",
    "time_distribution", "time_params",
    "resource_ref", "priority",
    "multi_instance", "mi_sequential", "mi_cardinality", "loop_max",
]

GATEWAY_COLUMNS = [
    "id", "name", "kind", "direction",
    "or_join_activation",
]

EVENT_COLUMNS = [
    "id", "name", "kind", "trigger", "interrupting",
    "attached_to", "time_params", "arrival_distribution", "arrival_params",
]

FLOW_COLUMNS = [
    "id", "name", "source_id", "target_id", "condition",
    "probability", "is_default",
]

RESOURCE_COLUMNS = [
    "id", "name", "capacity", "policy", "priority_attribute",
]

SCENARIO_COLUMNS = [
    "id", "name", "duration", "seed", "replications",
    "warmup", "is_base", "run_mode", "target_cases", "overrides",
]

DOCUMENT_COLUMNS = [
    "id", "name", "kind", "object_ref", "source_activity", "target_activity",
]

MANUAL_ACTION_COLUMNS = [
    "activity_id", "activity_name", "lane_id", "resource_ref", "is_manual",
]


@dataclass
class Tables:
    """Container for the six tables produced by the parser."""

    activities: pd.DataFrame
    gateways: pd.DataFrame
    events: pd.DataFrame
    flows: pd.DataFrame
    resources: pd.DataFrame
    scenarios: pd.DataFrame
    documents: pd.DataFrame
    manual_actions: pd.DataFrame
    # Global metadata collected from the root <definitions> extensions.
    validation_metadata: dict[str, Any] = field(default_factory=dict)
    process_id: str | None = None
    # Parser-level warnings (e.g. multi-process collaboration, ignored elements).
    warnings: list[str] = field(default_factory=list)
    # Collaboration profile for hybrid support/rejection policy.
    has_collaboration: bool = False
    process_count: int = 0
    participants_count: int = 0
    message_flows_count: int = 0
    selected_process_id: str | None = None

    def summary(self) -> dict[str, int]:
        return {
            "activities": len(self.activities),
            "gateways": len(self.gateways),
            "events": len(self.events),
            "flows": len(self.flows),
            "resources": len(self.resources),
            "scenarios": len(self.scenarios),
            "documents": len(self.documents),
            "manual_actions": len(self.manual_actions),
            "process_count": int(self.process_count),
            "participants_count": int(self.participants_count),
            "message_flows_count": int(self.message_flows_count),
        }


def create_empty_tables() -> Tables:
    return Tables(
        activities=pd.DataFrame(columns=ACTIVITY_COLUMNS),
        gateways=pd.DataFrame(columns=GATEWAY_COLUMNS),
        events=pd.DataFrame(columns=EVENT_COLUMNS),
        flows=pd.DataFrame(columns=FLOW_COLUMNS),
        resources=pd.DataFrame(columns=RESOURCE_COLUMNS),
        scenarios=pd.DataFrame(columns=SCENARIO_COLUMNS),
        documents=pd.DataFrame(columns=DOCUMENT_COLUMNS),
        manual_actions=pd.DataFrame(columns=MANUAL_ACTION_COLUMNS),
    )
