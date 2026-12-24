"""The agent page: who sees it, what it says, and what it must never hold."""

import json
from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from nortpole.agents.models import RunStatus
from nortpole.chat.agent_preview import create_preview_chat
from nortpole.chat.agent_releases import AgentPublishRequest, get_agent_release_state, publish_agent_release
from nortpole.configs.constants import ANONYMOUS_USER_UUID, MessageType
from nortpole.db import agent_usage
from nortpole.db.agent_preview import AgentPreview, AgentPreviewDraft, PackAgentSource
from nortpole.db.agent_usage import count_use
from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.enums import AccountType, IncognitoRecordMode, LLMModelFlowType, Permission, PersonaSharePermission
from nortpole.db.models import (
    AgentRelease,
    ChatMessage,
    ChatSession,
    DocumentSet,
    LLMModelFlow,
    LLMProvider,
    ModelConfiguration,
    Persona,
    Tool,
    User,
    UserFile,
)
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.policy import RoutePolicy
from nortpole.governance.tool_catalog.catalog import CatalogPolicy, definition_hash
from nortpole.server.features.persona import about
from nortpole.server.features.persona.about import about_agent
from nortpole.server.settings.models import Settings
from nortpole.tools.constants import SEARCH_TOOL_ID
from nortpole.work.packs.models import NortPolePackEvaluation
from tests.nortpole_integration.test_agent_copy import _PERSON, _agent, _default_model, _release, _share, _user
from tests.nortpole_integration.test_tasks_flow import _up

pytestmark = pytest.mark.skipif(not _up(), reason="needs PostgreSQL")

_NOW = datetime.now(timezone.utc)


class _Cache(dict[str, bytes]):
    """Totals are kept for the whole workspace, so a test needs a cache of its own."""

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        assert ex == 3600
        self[key] = value.encode()


@pytest.fixture()
def cache() -> _Cache:
    return _Cache()


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch, cache: _Cache) -> Generator[Session, None, None]:
    """One transaction that is rolled back, with the default policies whatever this database holds."""
    monkeypatch.setattr(about, "DISABLE_VECTOR_DB", False)
    monkeypatch.setattr(about, "load_policy", RoutePolicy)
    monkeypatch.setattr(about.catalog, "load", CatalogPolicy)
    monkeypatch.setattr(about, "load_settings", Settings)
    monkeypatch.setattr(agent_usage, "get_cache_backend", lambda: cache)
    with get_session_with_current_tenant() as outer:
        with Session(bind=outer.connection(), join_transaction_mode="create_savepoint") as session:
            yield session
        outer.rollback()


def _chat(db: Session, agent: Persona, user: User | None, **fields) -> ChatSession:  # type: ignore[no-untyped-def]
    chat = ChatSession(persona_id=agent.id, user_id=user.id if user else None, **{"time_created": _NOW - timedelta(days=1), **fields})
    db.add(chat)
    db.flush()
    return chat


def _library(db: Session, owner: User, *, public: bool) -> DocumentSet:
    row = DocumentSet(name=f"Library {uuid4().hex[:8]}", description="", user_id=owner.id, is_public=public)
    db.add(row)
    db.flush()
    return row


def _tool(db: Session, agent: Persona, **fields) -> Tool:  # type: ignore[no-untyped-def]
    row = Tool(**{"name": f"tool-{uuid4().hex[:8]}", "display_name": "Ticket lookup", "description": "", "enabled": True, **fields})
    db.add(row)
    db.flush()
    agent.tools.append(row)
    db.flush()
    return row


def _search(db: Session, agent: Persona) -> None:
    agent.tools.append(db.query(Tool).filter(Tool.in_code_tool_id == SEARCH_TOOL_ID).one())
    db.flush()


def _model(db: Session, *, public: bool = True) -> ModelConfiguration:
    provider = LLMProvider(name=f"p-{uuid4().hex[:8]}", provider="openai", is_public=public)
    db.add(provider)
    db.flush()
    row = ModelConfiguration(llm_provider_id=provider.id, name="page-model", is_visible=True)
    row.llm_model_flows.append(LLMModelFlow(llm_model_flow_type=LLMModelFlowType.CHAT))
    db.add(row)
    db.flush()
    return row


# ---- who -----------------------------------------------------------------------------------------------------------

def test_only_people_who_can_use_the_agent_see_the_page(db: Session) -> None:
    owner, viewer, editor, stranger = (_user(db) for _ in range(4))
    admin = _user(db, [Permission.MANAGE_AGENTS.value, *_PERSON])
    agent = _agent(db, owner)
    _share(db, agent, viewer)
    _share(db, agent, editor, PersonaSharePermission.EDITOR)
    db.expire(agent)
    for person in (owner, viewer, editor, admin):
        assert about_agent(agent.id, person, db).audience == "shared"
    with pytest.raises(NortPoleError) as refused:
        about_agent(agent.id, stranger, db)
    with pytest.raises(NortPoleError) as missing:
        about_agent(2_000_000_000, stranger, db)
    assert refused.value.error_code == missing.value.error_code
    agent.deleted = True
    db.flush()
    with pytest.raises(NortPoleError):
        about_agent(agent.id, owner, db)


def test_the_answer_holds_no_people_test_chats_or_instructions(db: Session) -> None:
    owner, viewer = _user(db), _user(db)
    agent = _agent(db, owner, system_prompt="Saved secret instructions")
    _share(db, agent, viewer)
    release = _release(db, agent, owner, system_prompt="Published secret instructions", task_prompt="Secret reminder")
    release.verified_by = release.withdrawn_by = owner.id
    db.flush()
    sent = about_agent(agent.id, viewer, db).model_dump_json()
    for private in (str(owner.id), owner.email, viewer.email, str(release.test_chat_id), "secret", "Secret"):
        assert private not in sent


# ---- use -----------------------------------------------------------------------------------------------------------

def test_totals_appear_from_five_people(db: Session) -> None:
    owner = _user(db)
    quiet, busy = _agent(db, owner), _agent(db, owner)
    for agent, people in ((quiet, 4), (busy, 5)):
        for person in [_user(db) for _ in range(people)]:
            _chat(db, agent, person)
            _chat(db, agent, person)
    unused = _agent(db, owner)
    few = about_agent(quiet.id, owner, db).usage
    assert few is not None and (few.days, few.people, few.chats) == (30, None, None)
    # Nobody and somebody look the same.
    assert about_agent(unused.id, owner, db).usage == few
    many = about_agent(busy.id, owner, db).usage
    assert many is not None and (many.people, many.chats) == (5, 10)


def test_what_counts_as_use(db: Session) -> None:
    owner, person = _user(db), _user(db)
    agent, other = _agent(db, owner), _agent(db, owner)
    since = _NOW - timedelta(days=30)
    parent = _chat(db, agent, person)
    message = ChatMessage(chat_session_id=parent.id, message="", token_count=0, message_type=MessageType.ASSISTANT)
    db.add(message)
    db.flush()
    preview = AgentPreview(name="Draft", system_prompt="", model_configuration_id=1)
    _chat(db, agent, person, deleted=True)
    _chat(db, agent, person, agent_preview=preview, agent_preview_fingerprint="0" * 64)
    _chat(db, agent, person, incognito_record_mode=IncognitoRecordMode.FULL_HISTORY)
    _chat(db, agent, person, incognito_record_mode=IncognitoRecordMode.USAGE_ONLY)
    _chat(db, agent, person, spawned_by_message_id=message.id)
    _chat(db, other, person)
    assert count_use(db, since).get(agent.id, (0, 0)) == (1, 1)

    # The same moment, said in two time zones, falls on the same side of the line.
    _chat(db, agent, person, time_created=since.astimezone(timezone(timedelta(hours=14))))
    _chat(db, agent, person, time_created=(since - timedelta(seconds=1)).astimezone(timezone(timedelta(hours=-11))))
    assert count_use(db, since).get(agent.id, (0, 0)) == (1, 2)


def test_bots_and_visitors_add_chats_but_not_people(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    for kind in (AccountType.BOT, AccountType.SERVICE_ACCOUNT, AccountType.EXT_PERM_USER):
        account = _user(db)
        account.account_type = kind
        db.flush()
        _chat(db, agent, account, nortpolebot_flow=True)
    _chat(db, agent, None, nortpolebot_flow=True)
    visitor = db.get(User, UUID(ANONYMOUS_USER_UUID))
    if visitor is not None:
        _chat(db, agent, visitor)
    _chat(db, agent, owner)
    assert count_use(db, _NOW - timedelta(days=30)).get(agent.id, (0, 0)) == (1, 6 if visitor is not None else 5)
    agent.is_public = True
    db.flush()
    if visitor is not None:
        assert about_agent(agent.id, visitor, db).usage is None


def test_the_totals_are_counted_once_an_hour_and_say_their_real_period(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    for _ in range(5):
        _chat(db, agent, _user(db))
    first = about_agent(agent.id, owner, db).usage
    _chat(db, agent, _user(db))
    assert about_agent(agent.id, owner, db).usage == first
    monkeypatch.setattr(about, "load_settings", lambda: Settings(maximum_chat_retention_days=7.5))
    kept = about_agent(agent.id, owner, db).usage
    assert kept is not None and (kept.days, kept.people) == (7, 6)
    monkeypatch.setattr(about, "load_settings", lambda: Settings(maximum_chat_retention_days=0.01))
    assert about_agent(agent.id, owner, db).usage.days == 1  # type: ignore[union-attr]


# ---- what it reads and does ---------------------------------------------------------------------------------------

def test_a_library_the_person_cannot_open_is_only_counted(db: Session) -> None:
    owner, reader = _user(db), _user(db)
    agent = _agent(db, owner, is_public=True)
    _search(db, agent)
    open_library, closed = _library(db, owner, public=True), _library(db, owner, public=False)
    agent.document_sets = [open_library, closed]
    db.flush()
    page = about_agent(agent.id, reader, db)
    assert [library.id for library in page.reads.libraries] == [open_library.id]
    assert (page.reads.scope, page.reads.hidden_libraries) == ("chosen", 1)
    assert closed.name not in page.model_dump_json()


def test_what_the_saved_agent_reads(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    library = _library(db, owner, public=True)
    assert about_agent(agent.id, owner, db).reads.scope == "nothing"
    # Attached, but the agent has no search tool to read it with.
    agent.document_sets = [library]
    db.flush()
    assert (page := about_agent(agent.id, owner, db).reads).scope == "nothing" and page.libraries == []
    _search(db, agent)
    assert about_agent(agent.id, owner, db).reads.scope == "chosen"
    # Search without anything chosen looks through all the person can open.
    agent.document_sets = []
    db.flush()
    assert about_agent(agent.id, owner, db).reads.scope == "everything"


def test_uploaded_files_are_read_without_search(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    agent.user_files.append(UserFile(id=uuid4(), user_id=owner.id, file_id=uuid4().hex, name="Salaries.pdf"))
    db.flush()
    page = about_agent(agent.id, owner, db)
    assert (page.reads.scope, page.reads.files) == ("chosen", 1)
    assert "Salaries" not in page.model_dump_json()


def test_a_published_version_is_described_and_not_the_saved_agent(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    _search(db, agent)
    _tool(db, agent)
    saved, published = _library(db, owner, public=True), _library(db, owner, public=True)
    agent.document_sets = [saved]
    release = _release(db, agent, owner, document_set_ids=[published.id])
    page = about_agent(agent.id, owner, db)
    assert [library.id for library in page.reads.libraries] == [published.id]
    assert page.tools == [] and page.current_version == 1 and page.tested_at == release.tested_at
    # A version without a library does not search at all.
    release.configuration = release.configuration.model_copy(update={"document_set_ids": []})
    db.flush()
    assert about_agent(agent.id, owner, db).reads.scope == "nothing"


def test_a_guided_agent_says_that_it_needs_publishing(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    assert not about_agent(agent.id, owner, db).needs_publishing
    agent.agent_release_draft = AgentPreviewDraft(name=agent.name, system_prompt="", pilot="meeting-recap")
    db.flush()
    assert about_agent(agent.id, owner, db).needs_publishing
    _release(db, agent, owner, pilot="meeting-recap")
    assert not about_agent(agent.id, owner, db).needs_publishing


def test_tools_follow_the_tool_catalog(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    outside = _tool(db, agent, openapi_schema={"openapi": "3.0.0"})

    def state() -> dict[str, tuple[str, bool]]:
        return {t.name: (t.kind, t.allowed) for t in about_agent(agent.id, owner, db).tools}

    assert state() == {"Ticket lookup": ("outside", False)}
    approved = CatalogPolicy(
        kinds={"outside": True}, tools={str(outside.id): True},
        pins={str(outside.id): definition_hash(outside.name, outside.description, None, None, outside.openapi_schema)},
    )
    monkeypatch.setattr(about.catalog, "load", lambda: approved)
    assert state() == {"Ticket lookup": ("outside", True)}
    outside.description = "Does something else now"
    db.flush()
    assert state() == {"Ticket lookup": ("outside", False)}


# ---- model, pack and versions -------------------------------------------------------------------------------------

def test_the_model_part_follows_the_route_policy(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, reader = _user(db), _user(db)
    agent = _agent(db, owner, is_public=True)
    page = about_agent(agent.id, reader, db).model
    assert (page.data_class, page.allowed_kinds, page.redacted_kinds) == ("confidential", ["local", "private"], ["cloud"])
    assert (page.name, page.kind, page.allowed, page.data_classes) == (None, None, None, [])

    model = _model(db)
    agent.default_model_configuration_id = model.id
    db.flush()
    page = about_agent(agent.id, reader, db).model
    assert (page.name, page.kind, page.allowed, page.data_classes) == ("page-model", "cloud", False, ["public"])
    monkeypatch.setattr(about, "load_policy", lambda: RoutePolicy(route_kinds={str(model.llm_provider_id): "local"}))
    page = about_agent(agent.id, reader, db).model
    assert (page.kind, page.allowed) == ("local", True)
    assert page.data_classes == ["public", "internal", "confidential", "restricted"]


def test_a_model_the_person_cannot_use_has_no_name(db: Session) -> None:
    owner, reader = _user(db), _user(db)
    model = _model(db, public=False)
    agent = _agent(db, owner, is_public=True, default_model_configuration_id=model.id)
    page = about_agent(agent.id, reader, db).model
    assert (page.name, page.kind) == (None, "cloud")


def test_pack_results_are_those_of_the_published_pack_version(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    pack = f"page-{uuid4().hex[:8]}"
    source = PackAgentSource(pack_id=pack, version="1.0.0", agent_id="helper", digest="0" * 64)
    _release(db, agent, owner, pack_source=source)
    assert (page := about_agent(agent.id, owner, db).pack) is not None and page.evaluations == []
    for version, passed in (("1.0.0", 5), ("1.1.0", 6)):
        db.add(NortPolePackEvaluation(
            pack_id=pack, version=version, model_configuration_id=1, model_name="m", route_kind="local",
            passed=passed == 6, cases_total=6, cases_passed=passed, details=[{"question": "Hidden question"}]))
    db.flush()
    page = about_agent(agent.id, owner, db)
    assert page.pack is not None
    assert [(e.passed, e.cases_passed, e.cases_total) for e in page.pack.evaluations] == [(False, 5, 6)]
    assert "Hidden question" not in page.model_dump_json()


def test_versions_newest_first_with_their_notes(db: Session) -> None:
    owner, viewer = _user(db), _user(db)
    agent = _agent(db, owner)
    _share(db, agent, viewer)
    assert about_agent(agent.id, viewer, db).versions == []
    rows: list[AgentRelease] = []
    for version in (1, 2, 3):
        for row in rows:
            row.is_active = False
        db.flush()
        rows.append(_release(db, agent, owner, version))
    rows[0].change_note, rows[1].withdrawn_at = "First version", _NOW
    db.flush()
    page = about_agent(agent.id, viewer, db)
    assert [(v.version, v.status, v.change_note) for v in page.versions] == [
        (3, "current", None), (2, "withdrawn", None), (1, "earlier", "First version")]
    assert set(json.loads(page.model_dump_json())["versions"][0]) == {"version", "published_at", "status", "change_note"}


def test_a_note_given_when_publishing_reaches_the_page(db: Session) -> None:
    owner = _user(db)
    agent = _agent(db, owner)
    draft = AgentPreviewDraft(name=agent.name, system_prompt="Be brief", model_configuration_id=_default_model(db))
    test = create_preview_chat(draft, agent.id, owner, db)
    answer = ChatMessage(chat_session_id=test.id, message_type=MessageType.ASSISTANT, response_status=RunStatus.COMPLETE, message="Done", token_count=1)
    db.add(answer)
    db.flush()
    request = AgentPublishRequest(expected_active_version=None, preview_chat_id=test.id, test_response_id=answer.id, change_note="  Shorter answers\n")
    assert publish_agent_release(agent.id, request, owner, db).change_note == "Shorter answers"
    assert [v.change_note for v in about_agent(agent.id, owner, db).versions] == ["Shorter answers"]
    assert get_agent_release_state(agent.id, owner, db).versions[0].change_note == "Shorter answers"
    # Trying the agent out before publishing is not use.
    assert count_use(db, _NOW - timedelta(days=30)).get(agent.id, (0, 0)) == (0, 0)
