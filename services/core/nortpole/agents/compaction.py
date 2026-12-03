"""Build bounded model context without changing recorded execution output."""

import os
from collections.abc import Callable, Collection, Mapping
from functools import lru_cache
from time import monotonic
from typing import Protocol

from nortpole.agents.execution_records import completed_tool_call_ids
from nortpole.agents.models import (
    CompactionCheckpoint,
    CompactionMetadata,
    ContextBudget,
)
from nortpole.configs.model_configs import GEN_AI_INPUT_TOKEN_SAFETY_MARGIN
from nortpole.llm.interfaces import LLM, GenerationContext
from nortpole.llm.models import (
    AssistantMessage,
    GenerationOptions,
    GenerationRequest,
    ImageContentPart,
    Message,
    ReasoningEffort,
    SystemMessage,
    ToolChoiceOptions,
    ToolResultMessage,
    UserMessage,
)
from nortpole.prompts.compression_prompts import AGENT_COMPACTION_PROMPT
from nortpole.tracing.flows import LLMFlow
from nortpole.utils.logger import setup_logger

logger = setup_logger()

COMPACTION_TRIGGER_RATIO = 0.85
RECENT_CONTEXT_RATIO = 0.2
SUMMARY_OUTPUT_LIMIT = 2048
MAX_SUMMARY_BATCHES = 32
SUMMARY_TIMEOUT_SECONDS = 180
MESSAGE_OVERHEAD_TOKENS = 8
IMAGE_TOKEN_ESTIMATE = 2048


class ContextLimitError(ValueError):
    """Required input cannot fit the configured model input limit."""


class CheckpointMismatchError(ValueError):
    """The compaction checkpoint belongs to different source history."""


class _Encoding(Protocol):
    def encode(
        self, text: str, *, disallowed_special: Collection[str] = ...
    ) -> list[int]: ...

    def decode_bytes(self, tokens: list[int]) -> bytes: ...


class ApproximateEncoding:
    """Offline stand-in for tiktoken: one token per up to four characters.

    Stateless and reversible: each token packs its characters' code points
    (21 bits each) and the chunk length, so decoding never needs a table and
    never splits a character. Counts are estimates, which context budgeting
    allows for with its safety margin.
    """

    _CHUNK = 4
    _BITS = 21

    def encode(
        self,
        text: str,
        *,
        disallowed_special: Collection[str] = (),  # noqa: ARG002 - tiktoken's signature
    ) -> list[int]:
        tokens = []
        for start in range(0, len(text), self._CHUNK):
            chunk = text[start : start + self._CHUNK]
            value = 0
            for index, char in enumerate(chunk):
                value |= ord(char) << (self._BITS * index)
            tokens.append((value << 2) | (len(chunk) - 1))
        return tokens

    def decode_bytes(self, tokens: list[int]) -> bytes:
        mask = (1 << self._BITS) - 1
        chars: list[str] = []
        for token in tokens:
            value = token >> 2
            chars.extend(
                chr((value >> (self._BITS * index)) & mask)
                for index in range((token & 3) + 1)
            )
        return "".join(chars).encode("utf-8")


@lru_cache(maxsize=1)
def _encoder() -> _Encoding:
    """tiktoken's cl100k_base, or the approximate encoding when it cannot load.

    tiktoken downloads its encoding file on first use, so an install without
    outbound internet (NORTPOLE_OFFLINE_TOKENIZER=true) uses the approximate
    encoding directly instead of failing every agent run.
    """
    if os.environ.get("NORTPOLE_OFFLINE_TOKENIZER", "").lower() == "true":
        return ApproximateEncoding()
    try:
        import tiktoken

        return tiktoken.get_encoding("cl100k_base")
    except Exception as error:
        logger.warning(
            "Could not load the cl100k_base encoding (%s); using approximate "
            "token counts. Set NORTPOLE_OFFLINE_TOKENIZER=true to skip the "
            "download attempt.",
            error,
        )
        return ApproximateEncoding()


def count_tokens(text: str, *, cached_counts: Mapping[str, int] | None = None) -> int:
    if cached_counts is not None and (count := cached_counts.get(text)) is not None:
        return count
    return len(_encoder().encode(text, disallowed_special=()))


def head_and_tail_tokens(text: str, max_tokens: int) -> tuple[str, str, int]:
    """The head and tail of `text`, decoded, that together hold `max_tokens`
    tokens, and the token count of `text`. A text that fits is the head."""
    tokens = _encoder().encode(text, disallowed_special=())
    if len(tokens) <= max_tokens:
        return text, "", len(tokens)
    # Token boundaries can split a UTF-8 character; the parts keep whole ones.
    head_end = max_tokens // 2
    while (head := _strict_decode(tokens[:head_end])) is None:
        head_end -= 1
    tail_start = len(tokens) - (max_tokens - max_tokens // 2)
    while (tail := _strict_decode(tokens[tail_start:])) is None:
        tail_start += 1
    return head, tail, len(tokens)


def _strict_decode(tokens: list[int]) -> str | None:
    """The text of `tokens`, or None when they start or end inside a character."""
    try:
        return _encoder().decode_bytes(tokens).decode("utf-8")
    except UnicodeDecodeError:
        return None


def message_tokens(
    message: Message, token_counter: Callable[[str], int] = count_tokens
) -> int:
    count = token_counter(message.text) + MESSAGE_OVERHEAD_TOKENS
    if isinstance(message, AssistantMessage):
        count += token_counter(message.thinking)
        count += sum(
            token_counter(call.model_dump_json()) for call in message.tool_calls
        )
    elif isinstance(message, UserMessage) and not isinstance(message.content, str):
        count += sum(
            IMAGE_TOKEN_ESTIMATE
            for part in message.content
            if isinstance(part, ImageContentPart)
        )
    return count


def request_tokens(
    request: GenerationRequest, cached_counts: dict[str, int] | None = None
) -> int:
    """Count the request and retain only its text counts for the next request."""
    current_counts: dict[str, int] = {}

    def count(text: str) -> int:
        if (tokens := current_counts.get(text)) is None:
            tokens = count_tokens(text, cached_counts=cached_counts)
            current_counts[text] = tokens
        return tokens

    total = (
        count(request.system_prompt)
        + sum(count(tool.model_dump_json()) for tool in request.tools)
        + sum(message_tokens(message, count) for message in request.messages)
    )
    if cached_counts is not None:
        cached_counts.clear()
        cached_counts.update(current_counts)
    return total


def context_budget(model: LLM) -> ContextBudget:
    # max_input_tokens is already an input ceiling, not the total context window.
    limit = max(
        1, int(model.config.max_input_tokens * (1 - GEN_AI_INPUT_TOKEN_SAFETY_MARGIN))
    )
    return ContextBudget(
        input_limit=limit,
        trigger=max(1, int(limit * COMPACTION_TRIGGER_RATIO)),
        recent=max(1, int(limit * RECENT_CONTEXT_RATIO)),
        summary=max(1, min(SUMMARY_OUTPUT_LIMIT, limit // 8)),
    )


def checkpoint_boundary(
    messages: list[Message],
    checkpoint: CompactionCheckpoint,
    *,
    input_start: int | None = None,
) -> int:
    """Locate the inclusive cutoff without comparing reconstructed message content."""
    for index, message in enumerate(messages):
        if message.id == checkpoint.covered_through_message_id:
            boundary = index + 1
            if boundary not in history_boundaries(messages, input_start=input_start):
                raise CheckpointMismatchError(
                    "Compaction cutoff splits a tool exchange or covers unanswered input"
                )
            return boundary
    raise CheckpointMismatchError(
        f"Compaction cutoff {checkpoint.covered_through_message_id!r} is absent from the selected history"
    )


def working_messages(
    messages: list[Message],
    checkpoint: CompactionCheckpoint | None,
    *,
    input_start: int | None = None,
) -> list[Message]:
    if checkpoint is None:
        return list(messages)
    boundary = checkpoint_boundary(messages, checkpoint, input_start=input_start)
    prefix = messages[:boundary]
    retained: list[Message] = [m for m in prefix if isinstance(m, SystemMessage)]
    if checkpoint.summary:
        retained.append(
            SystemMessage(content=f"Conversation summary:\n{checkpoint.summary}")
        )
    latest_user = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if isinstance(messages[index], UserMessage)
        ),
        None,
    )
    if latest_user is not None and latest_user < boundary:
        retained.append(messages[latest_user])
    return retained + messages[boundary:]


def history_boundaries(
    messages: list[Message], *, input_start: int | None = None
) -> list[int]:
    """Preserve tool exchanges and unanswered input from input_start onward.

    Without a run boundary, retain the whole trailing unanswered input group.
    """
    boundaries: list[int] = []
    pending: set[str] = set()
    unanswered_input_start: int | None = None
    for index, message in enumerate(messages):
        if isinstance(message, AssistantMessage):
            unanswered_input_start = None
            pending = {
                call.id for call in message.tool_calls
            } & completed_tool_call_ids(messages, index)
        elif isinstance(message, ToolResultMessage):
            pending.discard(message.tool_call_id)
        elif (
            isinstance(message, UserMessage)
            and unanswered_input_start is None
            and (input_start is None or index >= input_start)
        ):
            unanswered_input_start = index
        if not pending:
            boundaries.append(index + 1)
    # Files and request context can precede the question as separate user messages.
    if unanswered_input_start is not None:
        return [end for end in boundaries if end <= unanswered_input_start]
    return boundaries


class _SummaryInput:
    def __init__(self, messages: list[Message]) -> None:
        self.messages = iter(messages)
        self.message: Message | None = None
        self.tokens: list[int] = []
        self.offset = 0
        self._advance()

    def _advance(self) -> None:
        self.message = next(self.messages, None)
        self.offset = 0
        if self.message is None:
            self.tokens = []
            return
        text = self.message.text
        metadata = self.message.metadata
        if (
            isinstance(metadata, CompactionMetadata)
            and metadata.compaction_text is not None
        ):
            text = metadata.compaction_text
        if isinstance(self.message, AssistantMessage):
            text += "\n" + "\n".join(
                call.model_dump_json() for call in self.message.tool_calls
            )
        self.tokens = _encoder().encode(text, disallowed_special=())

    def take(self, available: int) -> str:
        parts: list[str] = []
        while self.message is not None:
            source = self.message.role.value
            if isinstance(self.message, ToolResultMessage):
                source += f" {self.message.tool_name} ({self.message.tool_call_id})"
            header = f"{source} [continued]:\n" if self.offset else f"{source}:\n"
            available -= count_tokens(header) + 2
            if available <= 0:
                break
            end = min(len(self.tokens), self.offset + available)
            # A token boundary can split a UTF-8 character.
            while (text := _strict_decode(self.tokens[self.offset : end])) is None:
                end -= 1
            if end == self.offset and self.tokens:
                break
            parts.append(header + text)
            available -= end - self.offset
            self.offset = end
            if self.offset == len(self.tokens):
                self._advance()
        return "\n\n".join(parts)


def compact_history(
    model: LLM,
    history: list[Message],
    previous: CompactionCheckpoint | None,
    generation_context: GenerationContext,
    token_counter: Callable[[str], int] = count_tokens,
    *,
    input_start: int | None = None,
) -> CompactionCheckpoint:
    budget = context_budget(model)
    start = (
        checkpoint_boundary(history, previous, input_start=input_start)
        if previous
        else 0
    )
    boundaries = [
        end
        for end in history_boundaries(history, input_start=input_start)
        if end > start
    ]
    if not boundaries:
        raise ContextLimitError("No completed history is available for compaction")
    cutoff = boundaries[-1]
    tail_tokens = 0
    tail_end = len(history)
    for end in reversed(boundaries):
        tail_tokens += sum(
            message_tokens(message, token_counter) for message in history[end:tail_end]
        )
        tail_end = end
        if tail_tokens > budget.recent:
            break
        cutoff = end
    eligible_cutoff: int | None = None
    for end in reversed(boundaries):
        if end > cutoff:
            continue
        metadata = history[end - 1].metadata
        if (
            isinstance(metadata, CompactionMetadata)
            and not metadata.allow_compaction_cutoff
        ):
            continue
        eligible_cutoff = end
        break
    if eligible_cutoff is None:
        raise ContextLimitError(
            "No eligible history boundary is available for compaction"
        )
    cutoff = eligible_cutoff
    cutoff_message_id = history[cutoff - 1].id
    if cutoff_message_id is None:
        raise ContextLimitError("Compaction source message has no identity")
    summary = previous.summary if previous else ""
    input_budget = (
        budget.input_limit - budget.summary - token_counter(AGENT_COMPACTION_PROMPT)
    )
    if input_budget <= 0:
        raise ContextLimitError("The model input limit is too small for a summary")
    deadline = monotonic() + min(
        generation_context.total_timeout_s or SUMMARY_TIMEOUT_SECONDS,
        SUMMARY_TIMEOUT_SECONDS,
    )
    source = _SummaryInput(history[start:cutoff])
    for _ in range(MAX_SUMMARY_BATCHES):
        if source.message is None:
            break
        available = (
            input_budget
            - token_counter(summary)
            - MESSAGE_OVERHEAD_TOKENS
            - token_counter("Previous summary:\n\nHistory:\n")
        )
        if available <= 0:
            raise ContextLimitError("The summary leaves no room for history")
        batch = source.take(available)
        if not batch:
            raise ContextLimitError(
                "A summary source label exceeds the available input"
            )
        if generation_context.cancellation:
            generation_context.cancellation.check()
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise ContextLimitError("Compaction exceeded its time budget")
        response = model.invoke(
            GenerationRequest(
                system_prompt=AGENT_COMPACTION_PROMPT,
                messages=[
                    UserMessage(
                        content=f"Previous summary:\n{summary}\n\nHistory:\n{batch}"
                    )
                ],
                options=GenerationOptions(
                    max_tokens=budget.summary,
                    tool_choice=ToolChoiceOptions.NONE,
                    reasoning_effort=ReasoningEffort.OFF,
                ),
            ),
            generation_context.model_copy(
                update={
                    "flow": LLMFlow.CHAT_HISTORY_SUMMARIZATION,
                    "total_timeout_s": remaining,
                }
            ),
        )
        if not response.text.strip() or response.stop_reason in {"error", "aborted"}:
            raise ContextLimitError("The model did not produce a usable summary")
        summary = response.text.strip()
    if source.message is not None:
        raise ContextLimitError("History exceeds the bounded summary workload")
    checkpoint = CompactionCheckpoint(
        summary=summary,
        covered_through_message_id=cutoff_message_id,
    )
    before = sum(
        message_tokens(m, token_counter)
        for m in working_messages(history, previous, input_start=input_start)
    )
    after = sum(
        message_tokens(m, token_counter)
        for m in working_messages(history, checkpoint, input_start=input_start)
    )
    if after >= before:
        raise ContextLimitError("Compaction did not reduce the model context")
    return checkpoint
