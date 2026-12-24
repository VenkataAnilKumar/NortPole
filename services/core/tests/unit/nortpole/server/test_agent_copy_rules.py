"""Every field of an agent has a decision about what a copy does with it."""

from sqlalchemy import inspect

from nortpole.db.models import Persona
from nortpole.server.features.persona.copying import COPY_RULES, AgentCopyLeftOut
from nortpole.server.features.persona.models import PersonaUpsertRequest

# Other views of a field that is decided under its own name.
_VIEWS = {
    "active_release_version": "releases", "verified_release_version": "releases",
    "default_model_configuration": "default_model_configuration_id",
    "user": "user_id", "owner_group": "owner_group_id", "users": "user_shares", "groups": "group_shares",
}


def test_every_field_of_an_agent_is_decided() -> None:
    fields = set(inspect(Persona).attrs.keys())
    undecided = fields - set(COPY_RULES) - set(_VIEWS)
    assert not undecided, f"Decide in COPY_RULES what a copy does with: {sorted(undecided)}"
    assert not set(COPY_RULES) - fields, "COPY_RULES names a field that agents don't have"


def test_a_copied_field_can_be_part_of_the_request() -> None:
    requested = set(PersonaUpsertRequest.model_fields)
    names = {
        "labels": "label_ids", "document_sets": "document_set_ids", "hierarchy_nodes": "hierarchy_node_ids",
        "attached_documents": "document_ids", "tools": "tool_ids",
    }
    for field, rule in COPY_RULES.items():
        if rule in ("copied", "filtered"):
            assert names.get(field, field) in requested, field


def test_what_was_left_out_holds_no_names() -> None:
    assert {field.annotation for field in AgentCopyLeftOut.model_fields.values()} == {int, bool}
