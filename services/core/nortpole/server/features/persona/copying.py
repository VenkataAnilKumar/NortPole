"""Make a private copy of an agent for the person asking.

The copy starts from what people actually use: the published version when there is one, otherwise the saved agent. It
keeps only the knowledge, tools and model this person can use now, and the answer counts what was left out."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nortpole.access.hierarchy_access import get_user_external_group_ids
from nortpole.configs.app_configs import DISABLE_VECTOR_DB
from nortpole.db.agent_copies import copyable_agent_ids, free_copy_name
from nortpole.db.agent_preview import AgentPreviewDraft
from nortpole.db.agent_releases import active_agent_release, lock_agent_release_state
from nortpole.db.document_access import get_accessible_documents_by_ids
from nortpole.db.document_set import filter_document_set_ids_by_user_access
from nortpole.db.hierarchy import filter_accessible_hierarchy_node_ids
from nortpole.db.models import Persona, User
from nortpole.db.persona import create_update_persona, user_can_access_persona
from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.governance.route_policy.audit import record_audit
from nortpole.server.features.persona.models import PersonaUpsertRequest
from nortpole.server.features.tool.api import attachable_tools
from nortpole.server.manage.llm.api import get_valid_model_configuration_ids_for_persona
from nortpole.utils.audit import AuditAction, AuditOutcome

# What happens to every field of an agent when it is copied. A test compares this with the table, so a new column or
# link has to be decided here before it can be added.
#   copied:   carried over as it is
#   filtered: carried over as far as the person asking can use it
#   set:      given a value of its own
#   dropped:  not carried over
COPY_RULES: dict[str, Literal["copied", "filtered", "set", "dropped"]] = {
    "description": "copied",
    "starter_messages": "copied",
    "search_start_date": "copied",
    "system_prompt": "copied",
    "replace_base_system_prompt": "copied",
    "task_prompt": "copied",
    "datetime_aware": "copied",
    "icon_name": "copied",
    # Shown to everyone who can use the agent, never changed in place, and never deleted with an agent.
    "uploaded_image_id": "copied",
    "labels": "copied",
    "document_sets": "filtered",
    "hierarchy_nodes": "filtered",
    "attached_documents": "filtered",
    "tools": "filtered",
    "default_model_configuration_id": "filtered",
    "id": "set",
    "user_id": "set",
    "name": "set",
    "is_public": "set",
    "content_updated_at": "set",
    "copied_from_id": "set",
    "copied_from_version": "set",
    # Only the kind of guided agent, so that the copy has to be tested and published like any other.
    "agent_release_draft": "set",
    "user_files": "dropped",
    "chat_pack_id": "dropped",
    "chat_pack_agent_id": "dropped",
    "owner_group_id": "dropped",
    "builtin_persona": "dropped",
    "is_featured": "dropped",
    "is_listed": "dropped",
    "display_priority": "dropped",
    "deleted": "dropped",
    "public_permission": "dropped",
    "allow_copy": "dropped",
    "user_shares": "dropped",
    "group_shares": "dropped",
    "allowed_by_llm_providers": "dropped",
}


class AgentCopyLeftOut(BaseModel):
    """How many of each kind the copy does not have. Counts only: a name could be one the person may not see."""

    libraries: int = 0
    folders: int = 0
    documents: int = 0
    files: int = 0
    tools: int = 0
    # The original's model is not one this person can use here, so the copy uses the workspace default.
    model: bool = False


class AgentCopyResult(BaseModel):
    id: int
    name: str
    left_out: AgentCopyLeftOut
    # Guided agents answer only after their owner has tested and published them.
    needs_publishing: bool


def copy_agent(persona_id: int, user: User, db: Session) -> AgentCopyResult:
    # One copy at a time per person, so that two clicks can't pick the same name.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"agent-copy:{user.id}", 0))))
    # Publishing and changes to the agent's access wait until the copy is made, or the copy waits for them.
    lock_agent_release_state(db, persona_id, read=True)
    persona = db.get(Persona, persona_id, populate_existing=True)
    if persona is None or persona.deleted or not may_use(db, persona_id, user):
        raise NortPoleError(NortPoleErrorCode.PERSONA_NOT_FOUND, f"Agent with ID {persona_id} does not exist")
    if persona_id not in copyable_agent_ids(db, [persona]):
        raise NortPoleError(NortPoleErrorCode.INSUFFICIENT_PERMISSIONS, "This agent can't be copied.")

    release = active_agent_release(db, persona_id)
    source = release.configuration if release is not None else None
    if source is not None and source.pack_source is not None:
        from nortpole.work.packs.chat_agents import pack_chat_definition

        # Raises unless the pack version is active and carries a valid signature from a trusted signer.
        pack_chat_definition(db, source.pack_source, require_active=True)

    request, left_out = _request_for(persona, source, user, db)
    if source is not None and source.requires_knowledge and not request.document_set_ids:
        raise NortPoleError(
            NortPoleErrorCode.INVALID_INPUT,
            "You can't use any of this agent's Knowledge libraries, so a copy would have nothing to work with. Ask for access to a library first.",
        )
    version = release.version if release is not None else None
    try:
        created = create_update_persona(None, request, user, db, copied_from=(persona_id, version))
    except HTTPException as e:
        # Something the request names was removed or changed since it was read.
        raise NortPoleError(NortPoleErrorCode.CONFLICT, "The agent changed while it was being copied. Try again.") from e
    record_audit(
        AuditAction.AGENT_COPY, AuditOutcome.SUCCESS, actor=user, summary="Agent copied",
        resource_type="agent", resource_id=created.id,
        details={"copied_from": persona_id, "version": version, "left_out": left_out.model_dump()},
    )
    return AgentCopyResult(id=created.id, name=created.name, left_out=left_out, needs_publishing=request.pilot is not None)


def may_use(db: Session, persona_id: int, user: User) -> bool:
    """The rule Chat uses, and anyone who may edit the agent."""
    return user_can_access_persona(db, persona_id, user) or user_can_access_persona(db, persona_id, user, get_editable=True)


def _request_for(
    persona: Persona, source: AgentPreviewDraft | None, user: User, db: Session,
) -> tuple[PersonaUpsertRequest, AgentCopyLeftOut]:
    # A published version holds the instructions, libraries and model; the rest is only on the agent itself.
    prompts = source or persona
    model_id = source.model_configuration_id if source is not None else persona.default_model_configuration_id
    libraries = list(source.document_set_ids) if source is not None else [s.id for s in persona.document_sets]
    folders = [] if source is not None else [n.id for n in persona.hierarchy_nodes]
    documents = [] if source is not None else [d.id for d in persona.attached_documents]
    tools = [t.id for t in persona.tools]

    # Filtered for administrators as well. Creating an agent lets them attach folders without any check, but the copy
    # is meant to hold what this person can use.
    groups = get_user_external_group_ids(db, user) if folders or documents else []
    kept_libraries, kept_folders, kept_documents = set(), set(), set()
    if not DISABLE_VECTOR_DB:
        kept_libraries = filter_document_set_ids_by_user_access(db, libraries, user)
        kept_folders = filter_accessible_hierarchy_node_ids(db, folders, user.email, groups, user_id=user.id)
        kept_documents = {d.id for d in get_accessible_documents_by_ids(db, documents, user.email, groups, user_id=user.id)}
    kept_tools = {t.id for t in attachable_tools(db, user)} & set(tools)
    # Checked for a new agent: a model reserved for the original is not available to the copy.
    keep_model = model_id is not None and model_id in get_valid_model_configuration_ids_for_persona(None, user, db)

    request = PersonaUpsertRequest(
        name=free_copy_name(db, user, persona.name),
        description=persona.description,
        pilot=source.pilot if source is not None else None,
        # Said explicitly: an agent created without it is public.
        is_public=False,
        system_prompt=prompts.system_prompt or "",
        task_prompt=prompts.task_prompt or "",
        replace_base_system_prompt=prompts.replace_base_system_prompt,
        datetime_aware=prompts.datetime_aware,
        search_start_date=prompts.search_start_date,
        starter_messages=persona.starter_messages,
        icon_name=persona.icon_name,
        uploaded_image_id=persona.uploaded_image_id,
        label_ids=[label.id for label in persona.labels],
        document_set_ids=sorted(kept_libraries),
        hierarchy_node_ids=sorted(kept_folders),
        document_ids=sorted(kept_documents),
        tool_ids=sorted(kept_tools),
        default_model_configuration_id=model_id if keep_model else None,
    )
    left_out = AgentCopyLeftOut(
        libraries=len(set(libraries)) - len(kept_libraries),
        folders=len(folders) - len(kept_folders),
        documents=len(documents) - len(kept_documents),
        files=len(persona.user_files) if source is None else 0,
        tools=len(tools) - len(kept_tools),
        model=model_id is not None and not keep_model,
    )
    return request, left_out
