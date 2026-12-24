"""Make my own copy: who may copy which agent, and what the copy holds."""

import base64
import hashlib
import threading
from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from nortpole.auth import permissions
from nortpole.db.agent_preview import AgentPreview, AgentPreviewDraft, PackAgentSource
from nortpole.db.agent_releases import lock_agent_release_state
from nortpole.db.engine.sql_engine import get_session_with_current_tenant
from nortpole.db.enums import LLMModelFlowType, MCPServerStatus, Permission, PersonaSharePermission
from nortpole.db.llm import fetch_default_model
from nortpole.db.models import (
    AgentRelease,
    DocumentSet,
    LLMProvider__Persona,
    MCPServer,
    Persona,
    Persona__User,
    PersonaLabel,
    StarterMessage,
    Tool,
    User,
    UserFile,
)
from nortpole.db.persona import create_update_persona, get_minimal_persona_snapshots_for_user, update_persona_shared
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.server.features.persona import copying
from nortpole.server.features.persona.api import get_persona
from nortpole.server.features.persona.copying import AgentCopyLeftOut, copy_agent
from nortpole.server.features.persona.models import PersonaUpsertRequest
from nortpole.tools.constants import SEARCH_TOOL_ID
from nortpole.work.packs.manifest import Manifest, canonical_bytes
from nortpole.work.packs.models import NortPolePackSigner, NortPolePackVersion
from tests.nortpole_integration.test_tasks_flow import _up

pytestmark = pytest.mark.skipif(not _up(), reason="needs PostgreSQL")

_PACK = Path(__file__).resolve().parents[4] / "packs/horizontal/everyday-brief/manifest.yaml"
_PERSON = [Permission.ADD_AGENTS.value, Permission.BASIC_ACCESS.value]


def _user(db: Session, permissions: list[str] = _PERSON) -> User:
    user = User(email=f"copy-{uuid4().hex[:10]}@example.invalid", hashed_password="x", is_active=True, effective_permissions=permissions)
    db.add(user)
    db.flush()
    return user


def _agent(db: Session, owner: User, **fields) -> Persona:  # type: ignore[no-untyped-def]
    values = {"name": f"Contract helper {uuid4().hex[:8]}", "description": "Reads contracts", "system_prompt": "Saved instructions", "is_public": False}
    agent = Persona(user_id=owner.id, **{**values, **fields})
    db.add(agent)
    db.flush()
    return agent


def _share(db: Session, agent: Persona, user: User, permission: PersonaSharePermission = PersonaSharePermission.VIEWER) -> None:
    db.add(Persona__User(persona_id=agent.id, user_id=user.id, permission=permission))
    db.flush()


def _release(db: Session, agent: Persona, by: User, version: int = 1, **configuration) -> AgentRelease:  # type: ignore[no-untyped-def]
    model = configuration.pop("model_configuration_id", None) or _default_model(db)
    now = datetime.now(timezone.utc)
    release = AgentRelease(
        persona_id=agent.id, version=version, dependency_fingerprint="0" * 64, test_chat_id=uuid4(), test_response_id=1,
        tested_by=by.id, tested_at=now, published_by=by.id, published_at=now, is_active=True,
        configuration=AgentPreview(**{"name": agent.name, "system_prompt": "Published instructions", "model_configuration_id": model, **configuration}),
    )
    db.add(release)
    db.flush()
    db.expire(agent)
    return release


def _default_model(db: Session) -> int:
    model = fetch_default_model(db, LLMModelFlowType.CHAT)
    if model is None:
        pytest.skip("needs a default Chat model")
    return model.id


@pytest.fixture()
def db(monkeypatch: pytest.MonkeyPatch) -> Generator[Session, None, None]:
    """Everything happens in one transaction that is rolled back. The audit entry has its own connection, so it is caught."""
    entries: list[dict] = []
    # The checks are against the database; no search index is needed.
    monkeypatch.setattr(copying, "DISABLE_VECTOR_DB", False)
    monkeypatch.setattr(copying, "record_audit", lambda action, outcome, **rest: entries.append({"action": action.value, "outcome": outcome.value, **rest}))
    with get_session_with_current_tenant() as outer:
        with Session(bind=outer.connection(), join_transaction_mode="create_savepoint") as session:
            session.info["audit"] = entries
            yield session
        outer.rollback()


def _refused(db: Session, agent: Persona, user: User) -> NortPoleErrorCode:
    with pytest.raises(NortPoleError) as refused:
        copy_agent(agent.id, user, db)
    return refused.value.error_code


@pytest.mark.parametrize(
    ("audience", "allowed"),
    [
        ("private", {"owner", "administrator"}),
        ("shared", {"owner", "editor", "viewer", "administrator"}),
        ("company", {"owner", "editor", "viewer", "stranger", "administrator"}),
        # Taken off the list: only people who may change it still reach it.
        ("company, not listed", {"owner", "administrator"}),
    ],
)
def test_who_may_copy(db: Session, audience: str, allowed: set[str]) -> None:
    people = {name: _user(db) for name in ("owner", "editor", "viewer", "stranger")}
    people["administrator"] = _user(db, [Permission.MANAGE_AGENTS.value, *_PERSON])
    agent = _agent(db, people["owner"], is_public=audience.startswith("company"), is_listed="not listed" not in audience)
    if audience == "shared":
        _share(db, agent, people["editor"], PersonaSharePermission.EDITOR)
        _share(db, agent, people["viewer"])
    for name, person in people.items():
        if name in allowed:
            copy = db.get_one(Persona, copy_agent(agent.id, person, db).id)
            assert (copy.user_id, copy.is_public) == (person.id, False), name
        else:
            assert _refused(db, agent, person) == NortPoleErrorCode.PERSONA_NOT_FOUND, name


def test_the_button_needs_both_permissions(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    # This edition lets everyone create agents; the other one grants it per group.
    monkeypatch.setattr(permissions, "CE_UNGATED_PERMISSIONS", permissions.CE_UNGATED_PERMISSIONS - {Permission.ADD_AGENTS})
    owner, reader = _user(db), _user(db, [Permission.BASIC_ACCESS.value])
    agent = _agent(db, owner, is_public=True)
    hidden = _agent(db, owner)

    def offered(user: User) -> dict[int, bool]:
        return {a.id: a.permissions["copy"] for a in get_minimal_persona_snapshots_for_user(user, db, get_editable=False)}

    assert offered(owner)[agent.id] and offered(owner)[hidden.id]
    assert get_persona(agent.id, owner, db).permissions["copy"]
    # May use the agent, may not create one.
    assert offered(reader)[agent.id] is False
    assert get_persona(agent.id, reader, db).permissions["copy"] is False
    # May create agents, may not see this one.
    assert hidden.id not in offered(_user(db))
    # The built-in assistant is not an agent to copy.
    assert get_persona(0, owner, db).permissions["copy"] is False
    with pytest.raises(NortPoleError):
        copy_agent(0, owner, db)


def test_a_copy_is_private_and_starts_fresh(db: Session) -> None:
    owner, person, colleague = _user(db), _user(db), _user(db)
    label = PersonaLabel(name=f"Legal {uuid4().hex[:6]}")
    agent = _agent(
        db, owner, is_public=True, is_featured=True, display_priority=1, icon_name="Star", uploaded_image_id="picture",
        public_permission=PersonaSharePermission.EDITOR, task_prompt="Be brief", replace_base_system_prompt=True, datetime_aware=False,
        search_start_date=datetime(2026, 1, 1, tzinfo=timezone.utc), labels=[label],
        starter_messages=[StarterMessage(name="Start", message="Read this")],
    )
    _share(db, agent, colleague)
    release = _release(db, agent, owner, system_prompt="Saved instructions", task_prompt="Be brief", replace_base_system_prompt=True)
    release.verified_at, release.verified_by = datetime.now(timezone.utc), owner.id
    db.flush()

    result = copy_agent(agent.id, person, db)
    copy = db.get_one(Persona, result.id, populate_existing=True)
    assert result.name == copy.name == f"Copy of {agent.name}"
    assert (copy.user_id, copy.is_public, copy.is_featured, copy.is_listed, copy.display_priority) == (person.id, False, False, True, None)
    assert copy.public_permission == PersonaSharePermission.VIEWER and copy.allow_copy
    assert (copy.active_release_version, copy.verified_release_version, copy.agent_release_draft) == (None, None, None)
    assert not copy.user_shares and not copy.group_shares
    assert (copy.description, copy.system_prompt, copy.task_prompt, copy.replace_base_system_prompt) == ("Reads contracts", "Saved instructions", "Be brief", True)
    assert (copy.icon_name, copy.uploaded_image_id, [x.id for x in copy.labels]) == ("Star", "picture", [label.id])
    assert copy.starter_messages and copy.starter_messages[0].message == "Read this"
    assert (copy.copied_from_id, copy.copied_from_version) == (agent.id, 1)
    assert not result.needs_publishing

    entry = db.info["audit"][-1]
    assert (entry["action"], entry["resource_id"], entry["actor"]) == ("agent.copy", copy.id, person)
    assert (entry["details"]["copied_from"], entry["details"]["version"]) == (agent.id, 1)
    assert agent.name not in str(entry["details"]) + entry["summary"]


@pytest.mark.parametrize("administrator", [False, True])
def test_only_what_the_person_can_use_is_kept(db: Session, administrator: bool) -> None:
    owner = _user(db)
    person = _user(db, [*([Permission.MANAGE_AGENTS.value] if administrator else []), *_PERSON])
    open_library = DocumentSet(name=f"Open {uuid4().hex[:6]}", is_public=True, is_up_to_date=True)
    closed_library = DocumentSet(name=f"Closed {uuid4().hex[:6]}", is_public=False, is_up_to_date=True, user_id=owner.id)
    servers = [
        MCPServer(name=f"{name} {uuid4().hex[:6]}", server_url="https://mcp.example.invalid", owner=owner.email, is_public=public, status=MCPServerStatus.CONNECTED)
        for name, public in (("Open", True), ("Closed", False))
    ]
    db.add_all([open_library, closed_library, *servers])
    db.flush()
    open_tool, closed_tool = (Tool(name="look_up", description="Looks up", display_name="Look up", mcp_server_id=s.id, enabled=True) for s in servers)
    file = UserFile(id=uuid4(), user_id=owner.id, file_id=str(uuid4()), name="private.pdf")
    db.add_all([open_tool, closed_tool, file])
    db.flush()
    agent = _agent(db, owner, is_public=True, document_sets=[open_library, closed_library], tools=[open_tool, closed_tool], user_files=[file])

    result = copy_agent(agent.id, person, db)
    copy = db.get_one(Persona, result.id)
    kept = ({s.id for s in copy.document_sets}, {t.id for t in copy.tools}, list(copy.user_files))
    # Agent administrators may view every library, but not every tool. Nobody gets the owner's files.
    if administrator:
        assert kept == ({open_library.id, closed_library.id}, {open_tool.id}, [])
        assert result.left_out == AgentCopyLeftOut(tools=1, files=1)
    else:
        assert kept == ({open_library.id}, {open_tool.id}, [])
        assert result.left_out == AgentCopyLeftOut(libraries=1, tools=1, files=1)
    assert closed_library.name not in result.model_dump_json() and servers[1].name not in result.model_dump_json()


def test_without_a_search_index_no_library_is_kept(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    owner = _user(db)
    library = DocumentSet(name=f"Open {uuid4().hex[:6]}", is_public=True, is_up_to_date=True)
    agent = _agent(db, owner, document_sets=[library])
    monkeypatch.setattr(copying, "DISABLE_VECTOR_DB", True)
    result = copy_agent(agent.id, owner, db)
    assert result.left_out == AgentCopyLeftOut(libraries=1) and not db.get_one(Persona, result.id).document_sets


def test_a_model_reserved_for_the_original_is_replaced_by_the_default(db: Session) -> None:
    owner = _user(db)
    model_id = _default_model(db)
    agent = _agent(db, owner, default_model_configuration_id=model_id)
    assert db.get_one(Persona, copy_agent(agent.id, owner, db).id).default_model_configuration_id == model_id

    provider_id = agent.default_model_configuration.llm_provider_id
    db.add(LLMProvider__Persona(llm_provider_id=provider_id, persona_id=agent.id))
    db.flush()
    db.expire_all()
    result = copy_agent(agent.id, owner, db)
    assert result.left_out == AgentCopyLeftOut(model=True)
    assert db.get_one(Persona, result.id).default_model_configuration_id is None


def test_the_published_version_is_copied_not_the_draft(db: Session) -> None:
    owner, person = _user(db), _user(db)
    library = DocumentSet(name=f"Later {uuid4().hex[:6]}", is_public=True, is_up_to_date=True)
    db.add(library)
    db.flush()
    agent = _agent(db, owner, is_public=True)
    agent.agent_release_draft = AgentPreviewDraft(name=agent.name, system_prompt="Unpublished instructions")
    db.flush()
    # No version yet: the saved agent is what people use.
    assert db.get_one(Persona, copy_agent(agent.id, person, db).id).system_prompt == "Saved instructions"
    _release(db, agent, owner, version=3, document_set_ids=[library.id])
    copy = db.get_one(Persona, copy_agent(agent.id, person, db).id)
    assert (copy.system_prompt, copy.copied_from_version, [s.id for s in copy.document_sets]) == ("Published instructions", 3, [library.id])


def test_a_guided_agent_has_to_be_published_again(db: Session) -> None:
    owner, person = _user(db), _user(db)
    libraries = [DocumentSet(name=f"{uuid4().hex[:8]}", is_public=public, is_up_to_date=True, user_id=owner.id) for public in (True, False)]
    search = db.scalar(select(Tool).where(Tool.in_code_tool_id == SEARCH_TOOL_ID))
    db.add_all(libraries)
    db.flush()
    agent = _agent(db, owner, is_public=True, tools=[search] if search else [])
    agent.agent_release_draft = AgentPreviewDraft(name=agent.name, system_prompt="x", pilot="research", document_set_ids=[libraries[0].id])
    db.flush()
    assert _refused(db, agent, owner) == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS
    assert get_persona(agent.id, owner, db).permissions["copy"] is False

    release = _release(db, agent, owner, pilot="research", document_set_ids=[library.id for library in libraries])
    result = copy_agent(agent.id, person, db)
    draft = db.get_one(Persona, result.id).agent_release_draft
    assert result.needs_publishing and result.left_out.libraries == 1
    assert draft is not None and (draft.pilot, draft.document_set_ids, draft.system_prompt) == ("research", [libraries[0].id], "Published instructions")

    release.configuration = release.configuration.model_copy(update={"document_set_ids": [libraries[1].id]})
    db.flush()
    assert _refused(db, agent, person) == NortPoleErrorCode.INVALID_INPUT


def test_origin_is_shown_only_while_the_original_can_be_seen(db: Session) -> None:
    owner, person, friend = _user(db), _user(db), _user(db)
    agent = _agent(db, owner)
    _share(db, agent, person)
    copy = db.get_one(Persona, copy_agent(agent.id, person, db).id)
    _share(db, copy, friend)

    origin = get_persona(copy.id, person, db).copied_from
    assert origin is not None and (origin.id, origin.name, origin.version) == (agent.id, agent.name, None)
    # A friend who was never given the original does not learn of it.
    assert get_persona(copy.id, friend, db).copied_from is None
    agent.deleted = True
    db.flush()
    assert get_persona(copy.id, person, db).copied_from is None
    agent.deleted = False
    db.delete(db.get_one(Persona__User, (agent.id, person.id)))
    db.flush()
    assert get_persona(copy.id, person, db).copied_from is None


def test_an_owner_can_turn_copying_off(db: Session) -> None:
    owner, editor = _user(db), _user(db)
    agent = _agent(db, owner)
    _share(db, agent, editor, PersonaSharePermission.EDITOR)
    assert get_persona(agent.id, editor, db).allow_copy

    with pytest.raises(NortPoleError) as refused:
        update_persona_shared(agent.id, None, editor, db, allow_copy=False)
    assert refused.value.error_code == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS
    update_persona_shared(agent.id, None, owner, db, allow_copy=False)
    for person in (owner, editor):
        assert _refused(db, agent, person) == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS
        assert get_persona(agent.id, person, db).permissions["copy"] is False
    # Other changes to who has access leave it alone, also when an editor makes them.
    update_persona_shared(agent.id, None, editor, db, user_shares={editor.id: PersonaSharePermission.EDITOR})
    assert not agent.allow_copy
    update_persona_shared(agent.id, None, _user(db, [Permission.MANAGE_AGENTS.value, *_PERSON]), db, allow_copy=True)
    copy_agent(agent.id, editor, db)


def test_a_copy_never_takes_over_another_agent(db: Session) -> None:
    owner, friend = _user(db), _user(db)
    agent = _agent(db, owner)
    first = db.get_one(Persona, copy_agent(agent.id, owner, db).id)
    _share(db, first, friend)
    first.deleted = True
    db.flush()
    second = copy_agent(agent.id, owner, db)
    third = copy_agent(agent.id, owner, db)
    assert [second.name, third.name] == [f"Copy of {agent.name} (2)", f"Copy of {agent.name} (3)"]
    assert first.id not in (second.id, third.id)

    # Names are only taken within what the person can see, so a number never tells of someone else's copy.
    agent.is_public = True
    db.flush()
    assert copy_agent(agent.id, friend, db).name == f"Copy of {agent.name}"
    long = _agent(db, owner, name="n" * 400)
    assert len(copy_agent(long.id, owner, db).name) <= 200 and len(copy_agent(long.id, owner, db).name) <= 200


def _request(name: str) -> PersonaUpsertRequest:
    return PersonaUpsertRequest(name=name, description="", document_set_ids=[], tool_ids=[], system_prompt="", task_prompt="", datetime_aware=True, is_public=False)


def test_new_agents_beside_copies(db: Session) -> None:
    owner, other = _user(db), _user(db)
    administrator = _user(db, [Permission.MANAGE_AGENTS.value, *_PERSON])
    agent = _agent(db, owner, is_public=True)
    copies = [db.get_one(Persona, copy_agent(agent.id, person, db).id) for person in (owner, other)]
    assert copies[0].name == copies[1].name
    # Two people have a copy with this name. An administrator who picks it is told, as with one.
    with pytest.raises(Exception, match="already exists"):
        create_update_persona(None, _request(copies[0].name), administrator, db)

    # A new agent that takes over the row of a deleted copy is not a copy.
    copies[0].deleted, copies[0].allow_copy = True, False
    db.flush()
    fresh = db.get_one(Persona, create_update_persona(None, _request(copies[0].name), owner, db).id)
    assert fresh.id == copies[0].id
    assert (fresh.copied_from_id, fresh.copied_from_version, fresh.allow_copy) == (None, None, True)


def test_a_signed_pack_decides_whether_its_agents_can_be_copied(db: Session) -> None:
    owner, person = _user(db), _user(db)
    suffix = uuid4().hex[:8]
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    signer = NortPolePackSigner(key_id=f"copy-{suffix}", public_key=base64.b64encode(public_key).decode())
    library = DocumentSet(name=f"Pack {suffix}", is_public=True, is_up_to_date=True)
    db.add_all([signer, library])
    db.flush()

    def installed(version: str, **extra) -> tuple[Persona, NortPolePackVersion]:  # type: ignore[no-untyped-def]
        manifest = {**yaml.safe_load(_PACK.read_text(encoding="utf-8")), "id": f"copy-{suffix}", "version": version, **extra}
        manifest["agents"][0]["chat_pilot"] = "research"
        signed = canonical_bytes(manifest)
        row = NortPolePackVersion(
            pack_id=manifest["id"], version=version, active=True, manifest=Manifest.model_validate(manifest).model_dump(mode="json"),
            signed_manifest=signed.decode(), digest=hashlib.sha256(signed).hexdigest(),
            signature=base64.b64encode(key.sign(signed)).decode(), signer_key_id=signer.key_id,
        )
        db.add(row)
        agent_id = manifest["agents"][0]["id"]
        agent = _agent(db, owner, is_public=True, chat_pack_id=row.pack_id, chat_pack_agent_id=f"{agent_id}-{version}")
        _release(db, agent, owner, pilot="research", document_set_ids=[library.id], pack_source=PackAgentSource(
            pack_id=row.pack_id, version=version, agent_id=agent_id, digest=row.digest))
        return agent, row

    def offered(agent: Persona) -> bool:
        return get_persona(agent.id, person, db).permissions["copy"]

    closed, _ = installed("1.0.0")
    assert not offered(closed) and _refused(db, closed, person) == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS

    agent, row = installed("1.1.0", copyable=True)
    assert offered(agent)
    copy = db.get_one(Persona, copy_agent(agent.id, person, db).id)
    assert (copy.chat_pack_id, copy.chat_pack_agent_id) == (None, None)
    assert copy.agent_release_draft is not None and copy.agent_release_draft.pack_source is None

    row.active = False
    db.flush()
    assert not offered(agent) and _refused(db, agent, person) == NortPoleErrorCode.INSUFFICIENT_PERMISSIONS
    row.active, signer.revoked = True, True
    db.flush()
    assert _refused(db, agent, person) == NortPoleErrorCode.POLICY_BLOCKED


def test_a_copy_made_during_publishing_waits_for_the_new_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(copying, "record_audit", lambda *_, **__: None)
    made = SimpleNamespace(users=[], agents=[], result=None)
    try:
        with get_session_with_current_tenant() as db:
            owner = _user(db)
            agent = _agent(db, owner)
            _release(db, agent, owner)
            agent_id, owner_id = agent.id, owner.id
            db.commit()
            made.users.append(owner_id)
            made.agents.append(agent_id)

        def make_copy() -> None:
            with get_session_with_current_tenant() as db:
                made.result = copy_agent(agent_id, db.get_one(User, owner_id), db)

        with get_session_with_current_tenant() as db:
            lock_agent_release_state(db, agent_id)
            first = db.scalars(select(AgentRelease).where(AgentRelease.persona_id == agent_id)).one()
            first.is_active = False
            db.flush()
            thread = threading.Thread(target=make_copy)
            thread.start()
            thread.join(1)
            assert thread.is_alive() and made.result is None
            _release(db, db.get_one(Persona, agent_id), db.get_one(User, owner_id), version=2, system_prompt="Second version")
            db.commit()
        thread.join(20)
        assert made.result is not None
        made.agents.append(made.result.id)
        with get_session_with_current_tenant() as db:
            copy = db.get_one(Persona, made.result.id)
            assert (copy.system_prompt, copy.copied_from_version) == ("Second version", 2)
            # A hard delete of the original leaves the copy.
            db.delete(db.get_one(Persona, agent_id))
            db.commit()
            db.refresh(copy)
            assert copy.copied_from_id is None
    finally:
        with get_session_with_current_tenant() as db:
            for agent_id in made.agents:
                if (left := db.get(Persona, agent_id)) is not None:
                    db.delete(left)
            db.flush()
            for user_id in made.users:
                db.delete(db.get_one(User, user_id))
            db.commit()
