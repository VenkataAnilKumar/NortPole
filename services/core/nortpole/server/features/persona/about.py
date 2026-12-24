"""What the agent page tells everyone who can use an agent.

A separate answer from the editor's version history, which holds instructions, the names of testers and publishers and
links to test chats. None of those belong here; a test checks the fields."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from nortpole.configs.app_configs import DISABLE_VECTOR_DB
from nortpole.db.agent_preview import AgentPreview
from nortpole.db.agent_usage import AgentUsage, agent_usage
from nortpole.db.document_set import filter_document_set_ids_by_user_access
from nortpole.db.models import AgentRelease, DocumentSet, ModelConfiguration, Persona, User
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.policy import DATA_CLASSES, ROUTE_KINDS, decide, load_policy
from nortpole.governance.tool_catalog import catalog
from nortpole.server.features.persona.copying import may_use
from nortpole.server.manage.llm.api import get_valid_model_configuration_ids_for_persona
from nortpole.server.settings.store import load_settings
from nortpole.tools.constants import SEARCH_TOOL_ID

_MAX_VERSIONS = 50


class AboutLibrary(BaseModel):
    id: int
    name: str


class AboutReads(BaseModel):
    """What the agent looks things up in. "chosen": only what is listed. "everything": it searches all that the person
    asking can open, because nothing was chosen. "nothing": it does not search."""

    scope: Literal["nothing", "chosen", "everything"]
    libraries: list[AboutLibrary] = []
    # Libraries the agent has that this person can't open. A count, because a name could be one they may not see.
    hidden_libraries: int = 0
    folders: int = 0
    documents: int = 0
    files: int = 0


class AboutTool(BaseModel):
    name: str
    kind: catalog.Kind
    # Whether the workspace's tool catalog lets chats use it now.
    allowed: bool


class AboutModel(BaseModel):
    """Which kinds of route chats with this agent may use."""

    data_class: str
    allowed_kinds: list[str]
    # Kinds whose requests have sensitive patterns replaced before they are sent.
    redacted_kinds: list[str]
    # The agent's own model. All None when it has none and the workspace or the person chooses; no name when this
    # person can't use the model.
    name: str | None = None
    kind: str | None = None
    allowed: bool | None = None
    # The data classes the policy allows on that kind.
    data_classes: list[str] = []


class AboutEvaluation(BaseModel):
    model_name: str
    route_kind: str
    passed: bool
    cases_passed: int
    cases_total: int
    run_at: datetime


class AboutPack(BaseModel):
    """The signed pack the agent comes from. Its evaluation cases test the pack's workflows, not this agent's chats."""

    id: str
    version: str
    evaluations: list[AboutEvaluation]


class AboutVersion(BaseModel):
    version: int
    published_at: datetime
    status: Literal["current", "earlier", "withdrawn"]
    change_note: str | None


class AgentAbout(BaseModel):
    audience: Literal["organization", "shared", "private"]
    # A guided agent answers only after its first version is published.
    needs_publishing: bool
    current_version: int | None
    # When the published configuration was tried in Chat, which every version has to be before it is published.
    tested_at: datetime | None
    reads: AboutReads
    tools: list[AboutTool]
    model: AboutModel
    pack: AboutPack | None
    versions: list[AboutVersion]
    # None for a visitor who is not signed in.
    usage: AgentUsage | None


def about_agent(persona_id: int, user: User, db: Session) -> AgentAbout:
    persona = db.get(Persona, persona_id)
    if persona is None or persona.deleted or not may_use(db, persona_id, user):
        raise NortPoleError(NortPoleErrorCode.PERSONA_NOT_FOUND, f"Agent with ID {persona_id} does not exist")
    releases = db.scalars(
        select(AgentRelease).where(AgentRelease.persona_id == persona_id).order_by(AgentRelease.version.desc())
    ).all()
    active = next((r for r in releases if r.is_active), None)
    published = active.configuration if active is not None else None
    draft = persona.agent_release_draft
    return AgentAbout(
        audience="organization" if persona.is_public else "shared" if persona.user_shares or persona.group_shares else "private",
        needs_publishing=active is None and draft is not None and draft.pilot is not None,
        current_version=active.version if active is not None else None,
        tested_at=active.tested_at if active is not None else None,
        reads=_reads(persona, published, user, db),
        # Chat gives a published version no tools; it only searches its own libraries.
        tools=[] if published is not None else _tools(persona),
        model=_model(persona, published, user, db),
        pack=_pack(published, db),
        versions=[
            AboutVersion(
                version=r.version, published_at=r.published_at, change_note=r.change_note,
                status="current" if r.is_active else "withdrawn" if r.withdrawn_at is not None else "earlier",
            )
            for r in releases[:_MAX_VERSIONS]
        ],
        usage=None if user.is_anonymous else agent_usage(db, persona_id, load_settings().maximum_chat_retention_days),
    )


def _reads(persona: Persona, published: AgentPreview | None, user: User, db: Session) -> AboutReads:
    if published is not None:
        library_ids = list(published.document_set_ids)
        folders = documents = files = 0
        searches = bool(library_ids)
    else:
        searches = not DISABLE_VECTOR_DB and any(t.in_code_tool_id == SEARCH_TOOL_ID for t in persona.tools)
        library_ids = [s.id for s in persona.document_sets] if searches else []
        folders = len(persona.hierarchy_nodes) if searches else 0
        documents = len(persona.attached_documents) if searches else 0
        # Uploaded files are read without the search tool.
        files = len(persona.user_files)
    visible = filter_document_set_ids_by_user_access(db, library_ids, user)
    rows = db.scalars(select(DocumentSet).where(DocumentSet.id.in_(visible)).order_by(DocumentSet.name)) if visible else []
    chosen = bool(library_ids or folders or documents)
    return AboutReads(
        scope="everything" if searches and not chosen else "chosen" if chosen or files else "nothing",
        libraries=[AboutLibrary(id=row.id, name=row.name) for row in rows],
        hidden_libraries=len(set(library_ids)) - len(visible),
        folders=folders, documents=documents, files=files,
    )


def _tools(persona: Persona) -> list[AboutTool]:
    policy = catalog.load()
    tools = []
    for t in persona.tools:
        if t.in_code_tool_id == SEARCH_TOOL_ID:
            continue  # Said under what the agent reads.
        kind = catalog.kind_of_row(t.in_code_tool_id, t.mcp_server_id, t.openapi_schema)
        if kind == "outside":
            current = catalog.definition_hash(t.name, t.description, t.mcp_input_schema, t.mcp_output_schema, t.openapi_schema)
            allowed = policy.kind_on("outside") and catalog.outside_status(policy, t.id, current) == "approved"
        else:
            allowed = policy.allows(t.id, kind)
        tools.append(AboutTool(name=t.display_name or t.name, kind=kind, allowed=t.enabled and allowed))
    return sorted(tools, key=lambda tool: tool.name.lower())


def _model(persona: Persona, published: AgentPreview | None, user: User, db: Session) -> AboutModel:
    policy = load_policy()
    # Chat treats everything as the default class.
    data_class = policy.default_data_class
    about = AboutModel(
        data_class=data_class, allowed_kinds=[k for k in ROUTE_KINDS if k in policy.allowed.get(data_class, [])],
        redacted_kinds=[k for k in ROUTE_KINDS if k in policy.redact_route_kinds],
    )
    model_id = published.model_configuration_id if published is not None else persona.default_model_configuration_id
    model = db.get(ModelConfiguration, model_id) if model_id is not None else None
    if model is None:
        return about
    decision = decide(policy, model.llm_provider_id)
    about.kind, about.allowed = decision.kind, decision.allowed
    about.data_classes = [c for c in DATA_CLASSES if decision.kind in policy.allowed.get(c, [])]
    if model.id in get_valid_model_configuration_ids_for_persona(persona, user, db):
        about.name = model.custom_display_name or model.display_name or model.name
    return about


def _pack(published: AgentPreview | None, db: Session) -> AboutPack | None:
    if published is None or published.pack_source is None:
        return None
    from nortpole.work.packs.chat_agents import pack_evaluations

    source = published.pack_source
    return AboutPack(id=source.pack_id, version=source.version, evaluations=[
        AboutEvaluation(model_name=e.model_name, route_kind=e.route_kind, passed=e.passed, cases_passed=e.cases_passed,
                        cases_total=e.cases_total, run_at=e.run_at)
        for e in pack_evaluations(db, source)
    ])
