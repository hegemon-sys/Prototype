"""XML namespaces used by the SSoT artifact.

BPMN 2.0.2 is the structural layer. BPSim 1.0/2.0 is the parametric layer,
nested inside bpmn:extensionElements. ssot-ext is the custom extension
namespace defined by the methodology (Chapter 2.4.4).
"""

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
BPSIM_NS = "http://www.bpsim.org/schemas/2.0"
SSOT_EXT_NS = "http://vkr.ssot-sim/schemas/ext/1.0"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

NSMAP = {
    "bpmn": BPMN_NS,
    "bpmndi": BPMNDI_NS,
    "bpsim": BPSIM_NS,
    "ssot": SSOT_EXT_NS,
    "xsi": XSI_NS,
}


def q(ns: str, tag: str) -> str:
    """Compose a Clark-notation qualified name: {namespace}tag."""
    return f"{{{ns}}}{tag}"


def bpmn(tag: str) -> str:
    return q(BPMN_NS, tag)


def bpsim(tag: str) -> str:
    return q(BPSIM_NS, tag)


def ssot(tag: str) -> str:
    return q(SSOT_EXT_NS, tag)
