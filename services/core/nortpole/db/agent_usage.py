"""How much an agent is used, as two totals."""

import json
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from nortpole.cache.factory import get_cache_backend
from nortpole.db.enums import AccountType
from nortpole.db.models import ChatSession, User

USAGE_DAYS = 30
# Below this many people a total could describe one person's use, so neither total is given.
MIN_PEOPLE = 5
_CACHE_SECONDS = 60 * 60


class AgentUsage(BaseModel):
    """Chats started in the last `days` days. Both totals are None when fewer than MIN_PEOPLE people used the agent;
    zero is not told apart from a few, because for an agent shared with one person that says whether they used it."""

    days: int
    people: int | None = None
    chats: int | None = None


def count_agent_use(db: Session, persona_id: int, since: datetime) -> tuple[int, int]:
    """People and chats. Left out: deleted chats, tests of a draft, incognito chats, and the chats helpers run inside
    another chat. A bot, a service account or a visitor who is not signed in adds to the chats, not to the people."""
    person = case((User.account_type == AccountType.STANDARD, ChatSession.user_id))
    people, chats = db.execute(
        select(func.count(func.distinct(person)), func.count())
        .select_from(ChatSession)
        .outerjoin(User, User.id == ChatSession.user_id)
        .where(
            ChatSession.persona_id == persona_id,
            ChatSession.time_created >= since,
            ChatSession.deleted.is_(False),
            ChatSession.agent_preview_fingerprint.is_(None),
            ChatSession.incognito_record_mode.is_(None),
            ChatSession.spawned_by_message_id.is_(None),
        )
    ).one()
    return people, chats


def agent_usage(db: Session, persona_id: int, retention_days: float | None) -> AgentUsage:
    """The totals, counted at most once an hour. `retention_days` is how long the workspace keeps chats, if it deletes
    them: a shorter period is said as it is, not as 30 days."""
    days = USAGE_DAYS if retention_days is None else max(1, min(USAGE_DAYS, int(retention_days)))
    cache = get_cache_backend()
    key = f"agent-usage:{persona_id}:{days}"
    kept = cache.get(key)
    if kept is not None:
        people, chats = json.loads(kept)
    else:
        people, chats = count_agent_use(db, persona_id, datetime.now(timezone.utc) - timedelta(days=days))
        cache.set(key, json.dumps([people, chats]), ex=_CACHE_SECONDS)
    return AgentUsage(days=days) if people < MIN_PEOPLE else AgentUsage(days=days, people=people, chats=chats)
