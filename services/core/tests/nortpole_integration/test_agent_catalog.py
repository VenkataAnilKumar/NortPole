"""The agent catalog: who may manage categories, what cards may say, and that nothing hints at an agent out of reach."""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from nortpole.configs.constants import MessageType
from nortpole.db import agent_usage
from nortpole.db.agent_preview import AgentPreviewDraft, PackAgentSource
from nortpole.db.enums import Permission
from nortpole.db.models import ChatMessage, ChatMessageFeedback, ChatSession, Persona, PersonaLabel, User
from nortpole.db.persona import (
    add_agent_category,
    create_assistant_label,
    create_update_persona,
    delete_persona_label,
    get_minimal_persona_snapshots_for_user,
    update_persona_label,
    update_persona_shared,
)
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.server.features.persona import catalog
from nortpole.server.features.persona.api import update_persona
from nortpole.server.features.persona.catalog import CatalogAgent, agent_catalog
from nortpole.server.features.persona.copying import copy_agent
from nortpole.server.features.persona.models import PersonaUpsertRequest
from nortpole.server.settings.models import Settings
from nortpole.work.packs.models import NortPolePackEvaluation
from tests.nortpole_integration.test_agent_about import _chat, cache  # noqa: F401
from tests.nortpole_integration.test_agent_about import db as _about_db  # noqa: F401
from tests.nortpole_integration.test_agent_copy import _PERSON, _agent, _release, _share, _user
from tests.nortpole_integration.test_tasks_flow import _up

pytestmark = pytest.mark.skipif(not _up(), reason="needs PostgreSQL")

_NOW = datetime.now(timezone.utc)


@pytest.fixture()
def db(_about_db: Session, monkeypatch: pytest.MonkeyPatch) -> Generator[Session, None, None]:  # noqa: F811
    monkeypatch.setattr(catalog, "load_settings", Settings)
    yield _about_db


def _label(db: Session, *, category: bool) -> PersonaLabel:
    row = PersonaLabel(name=f"Label {uuid4().hex[:8]}", is_category=category)
    db.add(row)
    db.flush()
    return row


def _request(agent: Persona, **fields) -> PersonaUpsertRequest:  # type: ignore[no-untyped-def]
    return PersonaUpsertRequest(**{
        "name": agent.name, "description": "d", "system_prompt": "s", "task_prompt": "", "datetime_aware": False,
        "document_set_ids": [], "tool_ids": [], "is_public": None, **fields})


def _rate(db: Session, chat: ChatSession, *votes: bool | None, sent: datetime = _NOW) -> None:
    answer = ChatMessage(chat_session_id=chat.id, message="", token_count=0, message_type=MessageType.ASSISTANT, time_sent=sent)
    db.add(answer)
    db.flush()
    for vote in votes:
        db.add(ChatMessageFeedback(chat_message_id=answer.id, is_positive=vote, feedback_text=None if vote is not None else "text only"))
        db.flush()


def _card(db: Session, user: User, agent: Persona) -> CatalogAgent:
    return next(a for a in agent_catalog(user, db).agents if a.id == agent.id)


# ---- who -----------------------------------------------------------------------------------------------------------

def test_the_catalog_holds_exactly_the_agents_in_the_persons_list(db: Session) -> None:
    owner, person = _user(db), _user(db)
    admin = _user(db, [Permission.MANAGE_AGENTS.value, *_PERSON])
    mine, public = _agent(db, person), _agent(db, owner, is_public=True)
    shared, private = _agent(db, owner), _agent(db, owner)
    hidden, deleted = _agent(db, owner, is_public=True, is_listed=False), _agent(db, owner, is_public=True, deleted=True)
    _share(db, shared, person)
    # Use of an agent out of reach must not show either.
    for other in [_user(db) for _ in range(6)]:
        _chat(db, private, other)
    db.expire_all()
    seen = {}
    for reader in (person, owner, admin):
        seen[reader.id] = [a.id for a in agent_catalog(reader, db).agents]
        assert len(seen[reader.id]) == len(set(seen[reader.id]))
        assert set(seen[reader.id]) == {p.id for p in get_minimal_persona_snapshots_for_user(reader, db, get_editable=False)}
    assert {mine.id, public.id, shared.id} <= set(seen[person.id])
    assert not {private.id, hidden.id, deleted.id} & set(seen[person.id])


# ---- use and ratings -----------------------------------------------------------------------------------------------

def test_use_shows_from_five_people(db: Session) -> None:
    owner = _user(db)
    quiet, busy, unused = (_agent(db, owner) for _ in range(3))
    for agent, people in ((quiet, 4), (busy, 5)):
        for person in [_user(db) for _ in range(people)]:
            _chat(db, agent, person)
            _chat(db, agent, person)
    assert [_card(db, owner, a).people for a in (quiet, busy, unused)] == [None, 5, None]


@pytest.mark.parametrize(("answers", "people", "shown"), [(9, 5, False), (10, 5, True), (10, 4, False)])
def test_a_helpful_share_needs_ten_answers_from_five_people(db: Session, answers: int, people: int, shown: bool) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    chats = [_chat(db, agent, _user(db)) for _ in range(people)]
    for i in range(answers):
        _rate(db, chats[i % people], i != 0)
    helpful = _card(db, owner, agent).helpful
    assert (helpful.model_dump() if helpful else None) == ({"percent": 90, "answers": 10} if shown else None)


def test_an_answer_counts_once_with_its_last_vote(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    chats = [_chat(db, agent, _user(db)) for _ in range(5)]
    for i in range(10):
        _rate(db, chats[i % 5], True, False, None) if i < 4 else _rate(db, chats[i % 5], False, True)
    # Neither a comment without a vote, nor an old answer, nor one in a chat that is not use.
    _rate(db, chats[0], None)
    _rate(db, chats[0], False, sent=_NOW - timedelta(days=91))
    _rate(db, _chat(db, agent, chats[0].user, deleted=True), False)
    helpful = _card(db, owner, agent).helpful
    assert helpful is not None and (helpful.percent, helpful.answers) == (60, 10)


def test_the_periods_follow_how_long_chats_are_kept(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _user(db)
    page = agent_catalog(owner, db)
    assert (page.usage_days, page.helpful_days) == (30, 90)
    monkeypatch.setattr(catalog, "load_settings", lambda: Settings(maximum_chat_retention_days=45))
    page = agent_catalog(owner, db)
    assert (page.usage_days, page.helpful_days) == (30, 45)


def test_totals_too_small_to_show_are_not_kept(db: Session, cache: dict[str, bytes]) -> None:  # noqa: F811
    owner = _user(db)
    agent = _agent(db, owner)
    _rate(db, _chat(db, agent, _user(db)), True)
    agent_catalog(owner, db)
    assert len(cache) == 2 and all(f'"{agent.id}"'.encode() not in kept for kept in cache.values())
    assert agent_usage.agent_usage(db, agent.id, None).people is None


# ---- dates and evaluations -----------------------------------------------------------------------------------------

def test_updated_is_when_people_last_got_something_new(db: Session) -> None:
    owner = _user(db)
    old, saved, published = (_agent(db, owner) for _ in range(3))
    before = db.scalar(text("select now()"))
    create_update_persona(saved.id, _request(saved), owner, db)
    versions = []
    for version, days in ((1, 9), (2, 3), (3, 1)):
        versions.append(_release(db, published, owner, version))
        versions[-1].published_at, versions[-1].is_active = _NOW - timedelta(days=days), False
        db.flush()
    # Written last, so that the database gives a version that is not the active one last.
    for release, change in ((versions[1], {"is_active": True}), (versions[2], {"change_note": "Withdrawn"})):
        for field, value in change.items():
            setattr(release, field, value)
        db.flush()
    published.content_updated_at = _NOW
    db.flush()
    assert _card(db, owner, old).updated_at is None
    assert _card(db, owner, saved).updated_at == before
    assert _card(db, owner, published).updated_at == _NOW - timedelta(days=3)
    # Sharing changes who can use it, not what it is.
    update_persona_shared(old.id, None, owner, db, is_public=True)
    assert _card(db, owner, old).updated_at is None


def test_a_pack_counts_as_passed_for_exactly_its_version(db: Session) -> None:
    owner = _user(db)
    pack = f"pack-{uuid4().hex[:8]}"
    for version, model, passed in (("1.0.0", 1, False), ("1.0.0", 2, True), ("1.1.0", 1, False)):
        db.add(NortPolePackEvaluation(
            pack_id=pack, version=version, model_configuration_id=model, model_name="m", route_kind="local",
            passed=passed, cases_total=1, cases_passed=int(passed), details=[]))
    agents = {}
    for version in ("1.0.0", "1.1.0", "1.2.0"):
        agents[version] = _agent(db, owner)
        source = PackAgentSource(pack_id=pack, version=version, agent_id="agent", digest="0" * 64)
        _release(db, agents[version], owner, pack_source=source)
    plain = _agent(db, owner)
    assert [_card(db, owner, a).pack_passed for a in (*agents.values(), plain)] == [True, False, False, False]


# ---- categories ----------------------------------------------------------------------------------------------------

def _refused(code: NortPoleErrorCode, call) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(NortPoleError) as refused:
        call()
    assert refused.value.error_code == code


def test_an_agent_has_at_most_one_category_however_it_is_saved(db: Session) -> None:
    owner = _user(db)
    one, two, label = _label(db, category=True), _label(db, category=True), _label(db, category=False)
    agent, versioned = _agent(db, owner), _agent(db, owner)
    _release(db, versioned, owner)
    both, fine = [one.id, two.id], [one.id, label.id]
    saves = [
        lambda ids: create_update_persona(agent.id, _request(agent, label_ids=ids), owner, db),
        lambda ids: update_persona_shared(agent.id, None, owner, db, label_ids=ids),
        lambda ids: update_persona(versioned.id, _request(versioned, label_ids=ids), owner, db),
    ]
    for save, target in zip(saves, (agent, agent, versioned), strict=True):
        _refused(NortPoleErrorCode.INVALID_INPUT, lambda: save(both))
        db.refresh(target)
        save([])
        save(fine)
        db.refresh(target)
        assert {x.id for x in target.labels} == set(fine)
    new = _request(agent, name=f"New {uuid4().hex[:8]}")
    _refused(NortPoleErrorCode.INVALID_INPUT, lambda: create_update_persona(None, new.model_copy(update={"label_ids": both}), owner, db))
    copied = db.get(Persona, copy_agent(agent.id, owner, db).id)
    assert copied is not None and {x.id for x in copied.labels} == set(fine)


def test_a_draft_of_a_versioned_agent_keeps_its_labels_apart(db: Session) -> None:
    owner, stranger = _user(db), _user(db)
    label = _label(db, category=True)
    agent = _agent(db, owner)
    _release(db, agent, owner)
    with pytest.raises(NortPoleError):
        update_persona(agent.id, _request(agent, label_ids=[label.id]), stranger, db)
    db.expire_all()
    update_persona(agent.id, _request(agent, label_ids=None), owner, db)
    assert isinstance(agent.agent_release_draft, AgentPreviewDraft) and agent.labels == []


def test_a_label_in_use_becomes_a_category_unless_an_agent_would_get_two(db: Session) -> None:
    owner = _user(db)
    name = f"Legal {uuid4().hex[:8]}"
    label = create_assistant_label(db, name)
    agent = _agent(db, owner, labels=[label])
    category = add_agent_category(db, name.upper())
    assert category.id == label.id and category.is_category and agent.labels[0].is_category
    _refused(NortPoleErrorCode.DUPLICATE_RESOURCE, lambda: add_agent_category(db, name))

    second = _label(db, category=False)
    agent.labels.append(second)
    _agent(db, owner, labels=[_label(db, category=False), second])
    db.flush()
    _refused(NortPoleErrorCode.CONFLICT, lambda: add_agent_category(db, second.name))
    db.refresh(second)
    assert not second.is_category
    agent.labels.remove(label)
    db.flush()
    assert add_agent_category(db, second.name).is_category


def test_names_are_unique_whatever_their_case(db: Session) -> None:
    category = add_agent_category(db, f"Sales {uuid4().hex[:8]}")
    other = _label(db, category=False)
    _refused(NortPoleErrorCode.DUPLICATE_RESOURCE, lambda: create_assistant_label(db, category.name.lower()))
    _refused(NortPoleErrorCode.DUPLICATE_RESOURCE, lambda: update_persona_label(other.id, category.name.upper(), db))
    update_persona_label(category.id, category.name.upper(), db)
    db.refresh(category)
    assert category.name.startswith("SALES") and category.is_category


def test_deleting_a_category_keeps_its_agents(db: Session) -> None:
    owner = _user(db)
    category = _label(db, category=True)
    agent = _agent(db, owner, labels=[category])
    delete_persona_label(category.id, db)
    db.expire_all()
    assert db.get(Persona, agent.id) is not None and agent.labels == []
