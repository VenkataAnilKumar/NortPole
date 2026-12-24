"""Which agents may be copied, and what a copy is called."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from nortpole.auth.permissions import has_global_permission
from nortpole.db.enums import Permission
from nortpole.db.models import AgentRelease, Persona, User

NAME_MAX = 200


def copyable_agent_ids(db: Session, personas: Sequence[Persona]) -> set[int]:
    """The agents whose own settings allow a copy. Whether this person may use the agent is a separate question.

    At most two queries for a whole page: only agents that came from a signed pack need a lookup."""
    open_ids = {
        p.id for p in personas
        if p.allow_copy and not p.builtin_persona and not p.deleted
        # A guided agent that was never published can't be used yet, so there is nothing to copy.
        and not (p.active_release_version is None and p.agent_release_draft is not None and p.agent_release_draft.pilot)
    }
    from_packs = [p.id for p in personas if p.id in open_ids and p.chat_pack_id is not None]
    return open_ids - _closed_pack_agents(db, from_packs) if from_packs else open_ids


def _closed_pack_agents(db: Session, persona_ids: list[int]) -> set[int]:
    """Pack agents whose published pack version is not active or does not say its agents may be copied."""
    from nortpole.work.packs.chat_agents import versions_open_to_copying

    sources = {
        persona_id: (configuration.pack_source.pack_id, configuration.pack_source.version)
        for persona_id, configuration in db.execute(select(AgentRelease.persona_id, AgentRelease.configuration).where(
            AgentRelease.persona_id.in_(persona_ids), AgentRelease.is_active.is_(True)))
        if configuration.pack_source is not None
    }
    allowed = versions_open_to_copying(db, set(sources.values()))
    return {persona_id for persona_id in persona_ids if sources.get(persona_id) not in allowed}


def free_copy_name(db: Session, user: User, original: str) -> str:
    """"Copy of X", numbered when taken. Deleted agents count as taken: a new agent with the name of a deleted one takes
    over its row, and with it the old shares. The lookup covers the same agents as the name check on creation."""
    base = f"Copy of {original}"[: NAME_MAX - 8].rstrip()
    stmt = select(Persona.name).where(Persona.name.startswith(base, autoescape=True))
    if not has_global_permission(user, Permission.MANAGE_AGENTS):
        stmt = stmt.where(Persona.user_id == user.id)
    taken = set(db.scalars(stmt))
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base} ({number})"
    return name
