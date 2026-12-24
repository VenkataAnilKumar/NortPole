"""What the agent catalog sorts, filters and labels cards by, on top of the list of agents."""

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from nortpole.db.agent_usage import AgentHelpful, helpful_by_agent, usage_by_agent
from nortpole.db.models import AgentRelease, Persona, User
from nortpole.db.persona import visible_persona_ids
from nortpole.server.settings.store import load_settings
from nortpole.work.packs.chat_agents import packs_that_passed


class CatalogAgent(BaseModel):
    id: int
    # When people last got something new: the published version, or the last save of an agent without versions. None for
    # an agent that was last saved before this was recorded.
    updated_at: datetime | None
    # The signed pack version it comes from passed its evaluation on at least one model.
    pack_passed: bool
    # People in the last `usage_days` days, or None for fewer than five.
    people: int | None
    helpful: AgentHelpful | None


class AgentCatalog(BaseModel):
    usage_days: int
    helpful_days: int
    agents: list[CatalogAgent]


def agent_catalog(user: User, db: Session) -> AgentCatalog:
    """Only the agents this person can use, so nothing here says that another one exists."""
    ids = visible_persona_ids(user, db)
    saved = dict(db.execute(select(Persona.id, Persona.content_updated_at).where(Persona.id.in_(ids))).tuples().all())
    published = {
        release.persona_id: release
        for release in db.scalars(select(AgentRelease).where(AgentRelease.persona_id.in_(ids), AgentRelease.is_active.is_(True)))
    }
    sources = {agent: r.configuration.pack_source for agent, r in published.items() if r.configuration.pack_source is not None}
    passed = packs_that_passed(db, {(s.pack_id, s.version) for s in sources.values()})
    retention = load_settings().maximum_chat_retention_days
    usage_days, usage = usage_by_agent(db, retention)
    helpful_days, helpful = helpful_by_agent(db, retention)
    return AgentCatalog(usage_days=usage_days, helpful_days=helpful_days, agents=[
        CatalogAgent(
            id=agent,
            updated_at=published[agent].published_at if agent in published else updated_at,
            pack_passed=agent in sources and (sources[agent].pack_id, sources[agent].version) in passed,
            people=usage[agent].people if agent in usage else None,
            helpful=helpful.get(agent),
        )
        for agent, updated_at in saved.items()
    ])
