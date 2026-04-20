"""SSoT BPMN+BPSim -> DES simulation prototype.

Implements the transformation pipeline described in VKR Chapter 2.5-2.6:
parser -> validator -> mapper -> instantiator -> executor -> results.
"""

from .parser import parse_bpmn
from .validator import validate
from .mapper import map_to_abstract
from .executor import run as run_simulation
from .results import build_event_log, build_summary

__all__ = [
    "parse_bpmn",
    "validate",
    "map_to_abstract",
    "run_simulation",
    "build_event_log",
    "build_summary",
]
