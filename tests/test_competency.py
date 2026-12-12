import asyncio
from pathlib import Path

import pytest
import yaml

from semantic_mcp.samples import SAMPLE_NOTE
from semantic_mcp.server import build_server

QUESTIONS = sorted(Path(__file__).with_name("competency").glob("*.yaml"))


def at_path(value, path):
    if not path:
        return value
    part, *rest = path
    if part == "*":
        return [at_path(item, rest) for item in value]
    if part == "length":
        return len(value)
    return at_path(value[int(part)] if isinstance(value, list) else value[part], rest)


@pytest.mark.parametrize("path", QUESTIONS, ids=lambda path: path.stem)
def test_competency(ontology, sample_engine, path):
    question = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert question["status"] in {"draft", "confirmed"}
    assert question["question"] and question["answer_source"]
    server = build_server(ontology, sample_engine, sample_note=SAMPLE_NOTE)
    known_flags = {flag.id for flag in ontology.quality_flags}
    for call in question["calls"]:
        result = asyncio.run(server.call_tool(call["tool"], call["args"]))
        assert not result.is_error, question["question"]
        data = result.structured_content
        assert SAMPLE_NOTE in data["quality_notes"]
        assert set(data["quality_flags"]) <= known_flags
        if call["tool"] == "configured_room_count" and data["value"] is None:
            assert data["missing_reason"]
        for key, expected in call["expect"].get("equals", {}).items():
            assert at_path(data, key.split(".")) == expected, (question["question"], key)
        for key, expected in call["expect"].get("contains", {}).items():
            value = at_path(data, key.split("."))
            for item in expected:
                if key == "quality_notes":
                    assert any(item in note for note in value), (question["question"], item)
                else:
                    assert item in value, (question["question"], key, item)
