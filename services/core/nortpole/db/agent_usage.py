"""How much agents are used and how helpful their answers were, as totals for each agent."""

import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from nortpole.cache.factory import get_cache_backend
from nortpole.db.enums import AccountType
from nortpole.db.models import ChatMessage, ChatMessageFeedback, ChatSession, User

USAGE_DAYS = 30
HELPFUL_DAYS = 90
# Below this many people a total could describe one person's use, so no total is given.
MIN_PEOPLE = 5
# Below this many rated answers a share says little.
MIN_RATED_ANSWERS = 10
_CACHE_SECONDS = 60 * 60

# A bot, a service account or a visitor who is not signed in adds to the chats, not to the people.
_PERSON = case((User.account_type == AccountType.STANDARD, ChatSession.user_id))
# Not use: deleted chats, tests of a draft, incognito chats, and the chats helpers run inside another chat.
_IS_USE = (
    ChatSession.persona_id.is_not(None),
    ChatSession.deleted.is_(False),
    ChatSession.agent_preview_fingerprint.is_(None),
    ChatSession.incognito_record_mode.is_(None),
    ChatSession.spawned_by_message_id.is_(None),
)


class AgentUsage(BaseModel):
    """Chats started in the last `days` days. Both totals are None when fewer than MIN_PEOPLE people used the agent;
    zero is not told apart from a few, because for an agent shared with one person that says whether they used it."""

    days: int
    people: int | None = None
    chats: int | None = None


class AgentHelpful(BaseModel):
    """The share of rated answers that were rated helpful, rounded down."""

    percent: int
    answers: int


def count_use(db: Session, since: datetime) -> dict[int, tuple[int, int]]:
    """People and chats for each agent."""
    rows = db.execute(
        select(ChatSession.persona_id, func.count(func.distinct(_PERSON)), func.count())
        .outerjoin(User, User.id == ChatSession.user_id)
        .where(ChatSession.time_created >= since, *_IS_USE)
        .group_by(ChatSession.persona_id)
    )
    return {agent: (people, chats) for agent, people, chats in rows}


def count_ratings(db: Session, since: datetime) -> dict[int, tuple[int, int, int]]:
    """People, helpful answers and rated answers for each agent. An answer counts once, with its last rating; its date
    is when it was given, because a rating has none."""
    last = (
        select(func.max(ChatMessageFeedback.id))
        .where(ChatMessageFeedback.is_positive.is_not(None))
        .group_by(ChatMessageFeedback.chat_message_id)
    )
    rows = db.execute(
        select(
            ChatSession.persona_id, func.count(func.distinct(_PERSON)),
            func.count().filter(ChatMessageFeedback.is_positive.is_(True)), func.count(),
        )
        .select_from(ChatMessageFeedback)
        .join(ChatMessage, ChatMessage.id == ChatMessageFeedback.chat_message_id)
        .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
        .outerjoin(User, User.id == ChatSession.user_id)
        .where(ChatMessageFeedback.id.in_(last), ChatMessage.time_sent >= since, *_IS_USE)
        .group_by(ChatSession.persona_id)
    )
    return {agent: (people, helpful, rated) for agent, people, helpful, rated in rows}


def _period(days: int, retention_days: float | None) -> int:
    """`retention_days` is how long the workspace keeps chats, if it deletes them. A shorter period is said as it is."""
    return days if retention_days is None else max(1, min(days, int(retention_days)))


def _hourly(name: str, days: int, count: Callable[[datetime], dict[int, tuple[int, ...]]]) -> dict[int, list[int]]:
    """The totals of the whole workspace, counted at most once an hour, without the agents too few people used."""
    cache = get_cache_backend()
    key = f"{name}:{days}"
    kept = cache.get(key)
    if kept is None:
        totals = count(datetime.now(timezone.utc) - timedelta(days=days))
        kept = json.dumps({agent: row for agent, row in totals.items() if row[0] >= MIN_PEOPLE})
        cache.set(key, kept, ex=_CACHE_SECONDS)
    return {int(agent): row for agent, row in json.loads(kept).items()}


def usage_by_agent(db: Session, retention_days: float | None) -> tuple[int, dict[int, AgentUsage]]:
    """The period in days, and the use of each agent that enough people used."""
    days = _period(USAGE_DAYS, retention_days)
    totals = _hourly("agent-use", days, lambda since: count_use(db, since))
    return days, {agent: AgentUsage(days=days, people=people, chats=chats) for agent, (people, chats) in totals.items()}


def agent_usage(db: Session, persona_id: int, retention_days: float | None) -> AgentUsage:
    days, usage = usage_by_agent(db, retention_days)
    return usage.get(persona_id, AgentUsage(days=days))


def helpful_by_agent(db: Session, retention_days: float | None) -> tuple[int, dict[int, AgentHelpful]]:
    """The period in days, and the helpful share of each agent with enough rated answers from enough people."""
    days = _period(HELPFUL_DAYS, retention_days)
    totals = _hourly("agent-ratings", days, lambda since: count_ratings(db, since))
    return days, {
        agent: AgentHelpful(percent=100 * helpful // rated, answers=rated)
        for agent, (_, helpful, rated) in totals.items() if rated >= MIN_RATED_ANSWERS
    }
