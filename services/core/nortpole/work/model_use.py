"""Model calls that work makes outside a chat: plans, drafts, claim checks, rewrites and pack evaluations.

They count for the person they are made for, and stop at the limits an administrator set, like that person's chats."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

from nortpole.db.enums import LLMModelFlowType
from nortpole.db.llm import fetch_default_model
from nortpole.db.models import User
from nortpole.server.query_and_chat.token_limit import check_model_spend_limits, check_token_rate_limits
from nortpole.tracing.framework.create import ensure_trace
from nortpole.tracing.framework.traces import TraceContentMode
from shared_configs.contextvars import CURRENT_USER_ID_CONTEXTVAR


@contextmanager
def counted_for(user: User, work: str) -> Iterator[None]:
    """Record the use of every model call made inside for this person. A call outside a trace is not recorded at all.
    Only the amounts are traced: the prompts hold passages from people's documents."""
    token = CURRENT_USER_ID_CONTEXTVAR.set(str(user.id))
    try:
        with ensure_trace(work, metadata={"user_id": str(user.id)}, content_mode=TraceContentMode.METADATA_ONLY):
            yield
    finally:
        CURRENT_USER_ID_CONTEXTVAR.reset(token)


def check_limits(user: User, model_configuration_id: int | None) -> None:
    """Raise RATE_LIMITED when this person, a group of theirs or the workspace has used up a limit. It takes a database
    connection of its own, so call it when none is held."""
    check_token_rate_limits(user)
    check_model_spend_limits(user, model_configuration_id)


def refuse_over_limit(db: Session, user: User) -> None:
    """For a click that queues work: say so now, instead of after the wait. The work checks again when it starts."""
    model = fetch_default_model(db, LLMModelFlowType.CHAT)
    check_limits(user, model.id if model is not None else None)
