from pathlib import Path
import textwrap

from ssot_sim.parser import parse_bpmn
from ssot_sim.validator import validate


SAMPLE = Path(__file__).parent.parent / "samples" / "procurement.bpmn"


def test_parser_detects_collaboration_profile(tmp_path):
    model = textwrap.dedent(
        """\
        <?xml version="1.0" encoding="UTF-8"?>
        <bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
                          id="Defs_1" targetNamespace="urn:test">
          <bpmn:collaboration id="Collab_1">
            <bpmn:participant id="P1" processRef="Process_A"/>
            <bpmn:participant id="P2" processRef="Process_B"/>
            <bpmn:messageFlow id="MF_1" sourceRef="Task_A" targetRef="Task_B"/>
          </bpmn:collaboration>
          <bpmn:process id="Process_A" isExecutable="false">
            <bpmn:startEvent id="Start_A"/>
            <bpmn:task id="Task_A"/>
            <bpmn:endEvent id="End_A"/>
            <bpmn:sequenceFlow id="Flow_A1" sourceRef="Start_A" targetRef="Task_A"/>
            <bpmn:sequenceFlow id="Flow_A2" sourceRef="Task_A" targetRef="End_A"/>
          </bpmn:process>
          <bpmn:process id="Process_B" isExecutable="false">
            <bpmn:startEvent id="Start_B"/>
            <bpmn:task id="Task_B"/>
            <bpmn:endEvent id="End_B"/>
            <bpmn:sequenceFlow id="Flow_B1" sourceRef="Start_B" targetRef="Task_B"/>
            <bpmn:sequenceFlow id="Flow_B2" sourceRef="Task_B" targetRef="End_B"/>
          </bpmn:process>
        </bpmn:definitions>
        """
    )
    path = tmp_path / "collaboration.bpmn"
    path.write_text(model, encoding="utf-8")
    tables = parse_bpmn(path)
    assert tables.has_collaboration
    assert tables.process_count == 2
    assert tables.participants_count == 2
    assert tables.message_flows_count == 1
    assert tables.selected_process_id is not None
    assert any("messageFlow" in w for w in tables.warnings)


def test_validator_r24_passes_supported_subset():
    tables = parse_bpmn(SAMPLE)
    tables.has_collaboration = True
    tables.process_count = 1
    tables.participants_count = 1
    tables.message_flows_count = 0
    report = validate(tables)
    by_id = {r.rule_id: r for r in report.results}
    assert by_id["R24"].status == "PASS"


def test_validator_r24_blocks_unsupported_collaboration():
    tables = parse_bpmn(SAMPLE)
    tables.has_collaboration = True
    tables.process_count = 2
    tables.participants_count = 2
    tables.message_flows_count = 1
    report = validate(tables)
    by_id = {r.rule_id: r for r in report.results}
    assert by_id["R24"].status == "FAIL"
