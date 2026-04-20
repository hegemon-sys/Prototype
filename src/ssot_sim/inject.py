"""Inject parameters from a filled scaffold workbook back into a BPMN file.

The strategy:
  1. Parse the original BPMN with lxml, preserving every element.
  2. Locate (or create) the root <bpmn:extensionElements>.
  3. Strip any existing <bpsim:BPSimData>.
  4. Build a fresh <bpsim:BPSimData> with one <bpsim:Scenario> per row of
     the Scenarios sheet. ElementParameters are nested inside the scenario
     marked is_base (or, if none, the first one).
  5. Write the new BPMN to the chosen path.

Resource policies from the Resources sheet are also written as
<ssot:ResourcePolicy> siblings of BPSimData under extensionElements.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from lxml import etree

from .namespaces import BPMN_NS, BPSIM_NS, SSOT_EXT_NS, NSMAP, bpmn, bpsim, ssot
from .scaffold import (
    SHEET_ACTIVITIES,
    SHEET_ARRIVALS,
    SHEET_RESOURCES,
    SHEET_SCENARIOS,
    SHEET_XOR,
)


_DIST_TAGS = {
    "deterministic": "ConstantDistribution",
    "normal": "NormalDistribution",
    "uniform": "UniformDistribution",
    "triangular": "TriangularDistribution",
    "exponential": "ExponentialDistribution",
    "lognormal": "LogNormalDistribution",
    "poisson": "PoissonDistribution",
}

_DIST_ATTR_MAP = {
    "deterministic": [("value", "value")],
    "normal": [("mean", "mean"), ("stddev", "standardDeviation")],
    "uniform": [("min", "min"), ("max", "max")],
    "triangular": [("min", "min"), ("mode", "mode"), ("max", "max")],
    "exponential": [("mean", "mean")],
    "lognormal": [("mean", "mean"), ("stddev", "standardDeviation")],
    "poisson": [("mean", "mean")],
}


class InjectError(RuntimeError):
    pass


def apply_params(
    bpmn_path: str | Path,
    xlsx_path: str | Path,
    out_path: str | Path,
) -> Path:
    bpmn_path = Path(bpmn_path)
    xlsx_path = Path(xlsx_path)
    out_path = Path(out_path)

    if not bpmn_path.exists():
        raise InjectError(f"BPMN not found: {bpmn_path}")
    if not xlsx_path.exists():
        raise InjectError(f"Workbook not found: {xlsx_path}")

    sheets = pd.read_excel(xlsx_path, sheet_name=None)
    activities_df = sheets.get(SHEET_ACTIVITIES, pd.DataFrame())
    xor_df = sheets.get(SHEET_XOR, pd.DataFrame())
    arrivals_df = sheets.get(SHEET_ARRIVALS, pd.DataFrame())
    resources_df = sheets.get(SHEET_RESOURCES, pd.DataFrame())
    scenarios_df = sheets.get(SHEET_SCENARIOS, pd.DataFrame())

    parser = etree.XMLParser(remove_blank_text=False)
    tree = etree.parse(str(bpmn_path), parser)
    root = tree.getroot()

    ext = _get_or_create_extension_elements(root)
    _strip_existing_bpsim(ext)
    _strip_existing_resource_policies(ext)

    bpsim_data = etree.SubElement(ext, bpsim("BPSimData"))
    scenarios = _scenarios_from_sheet(scenarios_df)
    if not scenarios:
        raise InjectError(
            "Scenarios sheet is empty — at least one row with duration/seed/replications required"
        )

    base_idx = next((i for i, s in enumerate(scenarios) if s.get("is_base")), 0)
    for i, scn in enumerate(scenarios):
        sc_el = etree.SubElement(
            bpsim_data, bpsim("Scenario"),
            id=str(scn["id"]),
            name=str(scn.get("name") or scn["id"]),
            base="true" if i == base_idx else "false",
        )
        sp = etree.SubElement(sc_el, bpsim("ScenarioParameters"))
        _add_text(sp, bpsim("Duration"), scn["duration"])
        _add_text(sp, bpsim("Seed"), scn["seed"])
        _add_text(sp, bpsim("Replications"), scn["replications"])
        if scn.get("warmup") is not None:
            _add_text(sp, bpsim("Warmup"), scn["warmup"])
        if scn.get("run_mode"):
            _add_text(sp, bpsim("RunMode"), scn["run_mode"])
        if scn.get("target_cases") is not None:
            _add_text(sp, bpsim("TargetCases"), scn["target_cases"])
        if i == base_idx:
            _emit_element_parameters(sc_el, activities_df, xor_df, arrivals_df, resources_df)

    for ssot_el in _resource_policy_elements(resources_df):
        ext.append(ssot_el)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(out_path), xml_declaration=True, encoding="UTF-8", pretty_print=True)
    return out_path


# --- DOM helpers -----------------------------------------------------------

def _get_or_create_extension_elements(root) -> Any:
    ext = root.find(bpmn("extensionElements"))
    if ext is None:
        ext = etree.SubElement(root, bpmn("extensionElements"))
        for prefix, uri in NSMAP.items():
            etree.register_namespace(prefix, uri)
    return ext


def _strip_existing_bpsim(ext) -> None:
    for child in list(ext):
        if child.tag == bpsim("BPSimData"):
            ext.remove(child)


def _strip_existing_resource_policies(ext) -> None:
    for child in list(ext):
        if child.tag == ssot("ResourcePolicy"):
            ext.remove(child)


# --- sheet decoders --------------------------------------------------------

def _scenarios_from_sheet(df: pd.DataFrame) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for _, r in df.iterrows():
        if not _has_value(r.get("id")):
            continue
        try:
            run_mode = str(r.get("run_mode") or "horizon").strip()
            target_cases = int(float(r["target_cases"])) if _has_value(r.get("target_cases")) else None
            scn = {
                "id": str(r["id"]).strip(),
                "name": str(r.get("name") or r["id"]).strip(),
                "duration": float(r["duration"]),
                "seed": int(float(r["seed"])),
                "replications": int(float(r["replications"])),
                "warmup": float(r["warmup"]) if _has_value(r.get("warmup")) else 0.0,
                "is_base": _coerce_bool(r.get("is_base", True)),
                "run_mode": run_mode,
                "target_cases": target_cases,
            }
        except (TypeError, ValueError) as e:
            raise InjectError(f"Scenarios row {r.to_dict()} invalid: {e}") from e
        out.append(scn)
    return out


def _emit_element_parameters(
    scenario_el,
    activities_df: pd.DataFrame,
    xor_df: pd.DataFrame,
    arrivals_df: pd.DataFrame,
    resources_df: pd.DataFrame,
) -> None:
    # Activities — TimeParameters/ProcessingTime
    for _, row in activities_df.iterrows():
        elem_ref = row.get("id")
        kind = row.get("distribution")
        if not _has_value(elem_ref) or not _has_value(kind):
            continue
        kind_str = str(kind).strip().lower()
        if kind_str not in _DIST_TAGS:
            raise InjectError(f"Activity {elem_ref}: unknown distribution '{kind}'")
        ep = etree.SubElement(scenario_el, bpsim("ElementParameters"), elementRef=str(elem_ref))
        tp = etree.SubElement(ep, bpsim("TimeParameters"))
        pt = etree.SubElement(tp, bpsim("ProcessingTime"))
        _emit_distribution(pt, kind_str, row)

    # XOR_Branches — ControlParameters/Probability
    for _, row in xor_df.iterrows():
        flow_id = row.get("flow_id")
        prob = row.get("probability")
        if not _has_value(flow_id):
            continue
        if not _has_value(prob):
            continue
        ep = etree.SubElement(scenario_el, bpsim("ElementParameters"), elementRef=str(flow_id))
        cp = etree.SubElement(ep, bpsim("ControlParameters"))
        pr = etree.SubElement(cp, bpsim("Probability"))
        pr.text = str(float(prob))

    # ArrivalSources — ControlParameters/InterTriggerTimer
    for _, row in arrivals_df.iterrows():
        eid = row.get("event_id")
        kind = row.get("distribution")
        if not _has_value(eid) or not _has_value(kind):
            continue
        kind_str = str(kind).strip().lower()
        if kind_str not in _DIST_TAGS:
            raise InjectError(f"Arrival {eid}: unknown distribution '{kind}'")
        ep = etree.SubElement(scenario_el, bpsim("ElementParameters"), elementRef=str(eid))
        cp = etree.SubElement(ep, bpsim("ControlParameters"))
        itt = etree.SubElement(cp, bpsim("InterTriggerTimer"))
        # ArrivalSources sheet only carries `mean`; build a minimal row-like
        # dict so the distribution emitter finds the value.
        _emit_distribution(itt, kind_str, {"mean": row.get("mean"), "value": row.get("mean")})

    # Resources — ResourceParameters/Quantity
    for _, row in resources_df.iterrows():
        rid = row.get("id")
        cap = row.get("capacity")
        if not _has_value(rid):
            continue
        ep = etree.SubElement(scenario_el, bpsim("ElementParameters"), elementRef=str(rid))
        rp = etree.SubElement(ep, bpsim("ResourceParameters"))
        q = etree.SubElement(rp, bpsim("Quantity"))
        q.text = str(int(float(cap))) if _has_value(cap) else "1"


def _emit_distribution(parent, kind: str, row) -> None:
    tag = _DIST_TAGS[kind]
    el = etree.SubElement(parent, bpsim(tag))
    for pkey, xattr in _DIST_ATTR_MAP[kind]:
        v = row[pkey] if isinstance(row, dict) else row.get(pkey)
        if not _has_value(v):
            raise InjectError(f"Distribution '{kind}' is missing required parameter '{pkey}'")
        el.set(xattr, str(float(v)))


def _resource_policy_elements(resources_df: pd.DataFrame):
    out = []
    for _, row in resources_df.iterrows():
        rid = row.get("id")
        policy = row.get("policy")
        if not _has_value(rid) or not _has_value(policy):
            continue
        policy_str = str(policy).strip().lower()
        if policy_str not in {"fifo", "priority", "lifo"}:
            continue
        rp = etree.Element(ssot("ResourcePolicy"),
                           resourceRef=str(rid),
                           strategy=policy_str.upper())
        out.append(rp)
    return out


# --- value helpers ---------------------------------------------------------

def _has_value(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, float) and pd.isna(v):
        return False
    if isinstance(v, str) and not v.strip():
        return False
    return True


def _coerce_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v) and not (isinstance(v, float) and pd.isna(v))
    if isinstance(v, str):
        return v.strip().lower() in {"true", "yes", "1", "y", "t"}
    return False


def _add_text(parent, tag: str, value: Any) -> None:
    el = etree.SubElement(parent, tag)
    if isinstance(value, float) and value.is_integer():
        el.text = str(int(value))
    else:
        el.text = str(value)
