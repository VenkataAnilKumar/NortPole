"""What the agent page and the catalog may tell people who can only use an agent."""

import typing
from uuid import uuid4

import pytest
from pydantic import BaseModel, ValidationError

from nortpole.chat.agent_releases import AgentPublishRequest
from nortpole.server.features.persona.about import AgentAbout
from nortpole.server.features.persona.api import AgentCategoryRequest, PersonaLabelPatchRequest
from nortpole.server.features.persona.catalog import AgentCatalog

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
# The same for the catalog: totals about an agent, never who used or rated it.
_CATALOG_FIELDS = {
    "AgentCatalog": {"usage_days", "helpful_days", "agents"},
    "CatalogAgent": {"id", "updated_at", "pack_passed", "people", "helpful"},
    "AgentHelpful": {"percent", "answers"},
}


def _models(annotation: typing.Any) -> set[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return {annotation}.union(*(_models(f.annotation) for f in annotation.model_fields.values()))
    return set().union(*(_models(part) for part in typing.get_args(annotation)))


def test_the_fields_of_the_answer_are_the_listed_ones() -> None:
    assert {m.__name__: set(m.model_fields) for m in _models(AgentAbout)} == _FIELDS
    assert {m.__name__: set(m.model_fields) for m in _models(AgentCatalog)} == _CATALOG_FIELDS


def test_a_category_needs_a_short_name() -> None:
    assert AgentCategoryRequest(name=" Legal ").name == PersonaLabelPatchRequest(label_name="Legal\n").label_name == "Legal"
    for bad in ("", "  ", "x" * 61):
        with pytest.raises(ValidationError):
            AgentCategoryRequest(name=bad)
        with pytest.raises(ValidationError):
            PersonaLabelPatchRequest(label_name=bad)


@pytest.mark.parametrize(("given", "kept"), [(None, None), ("", None), (" \n\x00 ", None), (" New model\n", "New model")])
def test_a_blank_note_is_no_note(given: str | None, kept: str | None) -> None:
    request = {"expected_active_version": None, "preview_chat_id": uuid4(), "test_response_id": 1}
    assert AgentPublishRequest(**request, change_note=given).change_note == kept
    with pytest.raises(ValidationError):
        AgentPublishRequest(**request, change_note="x" * 301)
