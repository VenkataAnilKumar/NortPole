"""What the agent page may tell people who can only use an agent."""

import typing
from uuid import uuid4

import pytest
from pydantic import BaseModel, ValidationError

from nortpole.chat.agent_releases import AgentPublishRequest
from nortpole.server.features.persona.about import AgentAbout

# Every field of the answer. Adding one is a decision: never a person, a test chat, or the instructions.
_FIELDS = {
    "AgentAbout": {"audience", "needs_publishing", "current_version", "tested_at", "reads", "tools", "model", "pack", "versions", "usage"},
    "AboutReads": {"scope", "libraries", "hidden_libraries", "folders", "documents", "files"},
    "AboutLibrary": {"id", "name"},
    "AboutTool": {"name", "kind", "allowed"},
    "AboutModel": {"data_class", "allowed_kinds", "redacted_kinds", "name", "kind", "allowed", "data_classes"},
    "AboutPack": {"id", "version", "evaluations"},
    "AboutEvaluation": {"model_name", "route_kind", "passed", "cases_passed", "cases_total", "run_at"},
    "AboutVersion": {"version", "published_at", "status", "change_note"},
    "AgentUsage": {"days", "people", "chats"},
}


def _models(annotation: typing.Any) -> set[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {annotation}.union(*(_models(f.annotation) for f in annotation.model_fields.values()))
    return set().union(*(_models(part) for part in typing.get_args(annotation)))


def test_the_fields_of_the_answer_are_the_listed_ones() -> None:
    assert {m.__name__: set(m.model_fields) for m in _models(AgentAbout)} == _FIELDS


@pytest.mark.parametrize(("given", "kept"), [(None, None), ("", None), (" \n\x00 ", None), (" New model\n", "New model")])
def test_a_blank_note_is_no_note(given: str | None, kept: str | None) -> None:
    request = {"expected_active_version": None, "preview_chat_id": uuid4(), "test_response_id": 1}
    assert AgentPublishRequest(**request, change_note=given).change_note == kept
    with pytest.raises(ValidationError):
        AgentPublishRequest(**request, change_note="x" * 301)
