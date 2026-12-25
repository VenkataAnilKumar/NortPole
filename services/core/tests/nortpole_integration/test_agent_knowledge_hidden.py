"""An agent people share must not tell them the names of what they can't open themselves."""

import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from nortpole.chat.agent_preview import create_preview_chat
from nortpole.chat.agent_releases import get_agent_release_state
from nortpole.db.agent_preview import AgentPreviewDraft
from nortpole.db.enums import AccessType, Permission, PersonaSharePermission
from nortpole.db.models import Document, DocumentSet, Persona, User
from nortpole.db.persona import (
    create_update_persona,
    get_minimal_persona_snapshots_for_user,
    get_minimal_persona_snapshots_paginated,
    get_persona_snapshots_for_user,
    get_persona_snapshots_paginated,
    upsert_persona,
)
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.server.features.persona.api import get_persona
from nortpole.server.features.persona.models import PersonaUpsertRequest
from tests.nortpole_integration.test_agent_copy import _PERSON, _agent, _share, _user, db  # noqa: F401
from tests.nortpole_integration.test_group_access import _doc, _source
from tests.nortpole_integration.test_tasks_flow import _up

pytestmark = pytest.mark.skipif(not _up(), reason="needs PostgreSQL")


@pytest.fixture()
def shared(db: Session):  # type: ignore[no-untyped-def]  # noqa: F811
    """A company agent with an open and a closed library, and a document whose address and title are private."""
    owner = _user(db)
    word = f"layoffs{uuid4().hex[:8]}"
    closed = DocumentSet(name=f"Falcon {word}", description=f"About {word}", user_id=owner.id, is_public=False)
    opened = DocumentSet(name=f"Handbook {uuid4().hex[:8]}", description="", user_id=owner.id, is_public=True)
    connector, credential, _ = _source(db, word, AccessType.PRIVATE)
    _doc(db, f"https://example.com/{word}", connector, credential)
    db.add_all([closed, opened])
    db.flush()
    document = db.get_one(Document, f"https://example.com/{word}")
    document.semantic_id = f"Plan {word}"
    agent = _agent(db, owner, is_public=True, document_sets=[closed, opened], attached_documents=[document])
    return owner, agent, closed, opened, document, word


def _lists(db: Session, user: User, agent: Persona) -> list:  # noqa: F811
    found = [
        get_minimal_persona_snapshots_for_user(user, db, get_editable=False),
        get_minimal_persona_snapshots_paginated(user, db, 0, 1000, get_editable=False),
        get_persona_snapshots_for_user(user, db, get_editable=False),
        get_persona_snapshots_paginated(user, db, 0, 1000, get_editable=False),
    ]
    return [next(a for a in agents if a.id == agent.id) for agents in found]


def test_nobody_reads_the_name_of_what_they_cannot_open(db: Session, shared) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _, agent, closed, opened, _, word = shared
    reader = _user(db)
    for answer in [*_lists(db, reader, agent), get_persona(agent.id, reader, db)]:
        assert word not in answer.model_dump_json()
        # The agent still counts as one that reads two libraries, and one of them has its name.
        assert {s.id: (s.name, s.hidden) for s in answer.document_sets} == {closed.id: ("", True), opened.id: (opened.name, False)}
    # The id of this document is its address, so it is not sent either.
    assert get_persona(agent.id, reader, db).attached_documents == []


def test_a_person_who_may_open_libraries_sees_them(db: Session, shared) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _, agent, closed, _, _, _ = shared
    librarian = _user(db, [Permission.READ_DOCUMENT_SETS.value, *_PERSON])
    for answer in [*_lists(db, librarian, agent), get_persona(agent.id, librarian, db)]:
        assert closed.name in {s.name for s in answer.document_sets}


def test_saving_the_form_keeps_what_the_editor_cannot_see(db: Session, shared) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _, agent, closed, opened, document, word = shared
    editor = _user(db)
    _share(db, agent, editor, PersonaSharePermission.EDITOR)
    form = get_persona(agent.id, editor, db)
    assert [(d.id, d.title, d.link, d.hidden) for d in form.attached_documents] == [(document.id, "", None, True)]
    assert closed.name not in json.dumps([s.model_dump(mode="json") for s in form.document_sets])
    saved = create_update_persona(
        agent.id,
        PersonaUpsertRequest(
            name="New name", description="", document_set_ids=[s.id for s in form.document_sets], tool_ids=[],
            system_prompt="Changed", task_prompt="", datetime_aware=False,
        ),
        editor, db,
    )
    assert {s.id for s in saved.document_sets} == {closed.id, opened.id}
    assert f"Falcon {word}" not in saved.model_dump_json() and f"Plan {word}" not in saved.model_dump_json()


def test_saving_keeps_an_attached_document_the_editor_cannot_open(db: Session, shared) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    _, agent, _, _, document, word = shared
    editor = _user(db)
    _share(db, agent, editor, PersonaSharePermission.EDITOR)
    opened, secret = f"https://example.com/open-{word}", f"https://example.com/secret-{word}"
    for name, access in ((opened, AccessType.PUBLIC), (secret, AccessType.PRIVATE)):
        connector, credential, _ = _source(db, name, access)
        _doc(db, name, connector, credential)
    db.flush()

    def save(document_ids: list[str], agent_id: int | None = agent.id) -> set[str]:
        saved = upsert_persona(user=editor, name=f"Agent {uuid4().hex[:8]}", description="", starter_messages=None, system_prompt="x", task_prompt="",
                               datetime_aware=False, is_public=None, db_session=db, persona_id=agent_id, document_ids=document_ids, commit=False)
        return {d.id for d in saved.attached_documents}

    assert save([document.id]) == {document.id}
    assert save([document.id, opened]) == {document.id, opened}
    # Only what was attached already: nobody adds what they can't open, to this agent or a new one.
    assert save([document.id, secret]) == {document.id}
    with pytest.raises(ValueError, match="not accessible"):
        save([document.id], None)
    # Once removed, it can't come back.
    assert save([opened]) == {opened}
    assert save([document.id, opened]) == {opened}


def test_versions_and_previews_do_not_tell_that_a_private_agent_exists(db: Session) -> None:  # noqa: F811
    owner, stranger, viewer = _user(db), _user(db), _user(db)
    agent = _agent(db, owner)
    _share(db, agent, viewer)
    draft = AgentPreviewDraft(name="Agent", system_prompt="Help")

    def answer(user: User, agent_id: int, ask) -> tuple[NortPoleErrorCode, str]:  # type: ignore[no-untyped-def]
        with pytest.raises(NortPoleError) as refused:
            ask(agent_id, user)
        return refused.value.error_code, refused.value.detail

    for ask in (lambda i, u: get_agent_release_state(i, u, db), lambda i, u: create_preview_chat(draft, i, u, db)):
        missing = answer(stranger, 2_000_000_000, ask)
        assert missing[0] == NortPoleErrorCode.NOT_FOUND
        assert answer(stranger, agent.id, ask) == missing
        assert answer(viewer, agent.id, ask)[0] == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS
