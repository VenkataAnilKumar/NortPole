"""When every attempt to reach a source fails, chat must not present an answer as sourced."""

from nortpole.chat.models import (
    ChatMessageMetadata,
    ChatReminderContext,
    MessageRendering,
)
from nortpole.chat.presentation import message_presentation
from nortpole.chat.prompt_utils import (
    build_chat_reminder,
    failed_tool_streak,
    sources_unavailable,
)
from nortpole.chat.renderer import MessageRenderer, ResponseLayout
from nortpole.llm.models import (
    AssistantMessage,
    TextContent,
    TextDeltaEvent,
    ToolCall,
    ToolResultMessage,
)
from nortpole.prompts.chat_prompts import (
    REQUIRE_CITATION_GUIDANCE,
    SOURCES_UNAVAILABLE_NOTICE,
    SOURCES_UNAVAILABLE_REMINDER,
)
from nortpole.server.query_and_chat.streaming_models import AgentResponseDelta, Packet


def _context(task_prompt: str | None = None) -> ChatReminderContext:
    return ChatReminderContext(
        has_open_url_tool=True,
        out_of_cycles=False,
        persona_task_prompt=task_prompt,
        has_context_documents=False,
    )


def _call(call_id: str) -> AssistantMessage:
    return AssistantMessage(
        content=[ToolCall(id=call_id, name="open_url", arguments={})]
    )


def _result(call_id: str, *, failed: bool) -> ToolResultMessage:
    return ToolResultMessage(
        tool_call_id=call_id,
        tool_name="open_url",
        content="network error" if failed else "page text",
        is_error=failed,
    )


def test_sources_unavailable_needs_a_failed_last_step_and_no_success() -> None:
    failed = _result("a", failed=True)
    worked = _result("b", failed=False)

    assert sources_unavailable([failed], [failed])
    assert not sources_unavailable([], [])
    assert not sources_unavailable([worked, failed], [failed])
    assert not sources_unavailable([failed, worked], [worked])


def test_failed_tool_streak_counts_latest_failed_steps() -> None:
    assert failed_tool_streak([]) == 0
    assert (
        failed_tool_streak(
            [
                _call("1"),
                _result("1", failed=True),
                _call("2"),
                _result("2", failed=True),
            ]
        )
        == 2
    )
    # A step with one working call breaks the streak.
    assert (
        failed_tool_streak(
            [
                _call("1"),
                _result("1", failed=True),
                _call("2"),
                _result("2", failed=False),
                _call("3"),
                _result("3", failed=True),
            ]
        )
        == 1
    )
    # A final answer without tool calls does not reset or extend it.
    assert (
        failed_tool_streak([_call("1"), _result("1", failed=True), AssistantMessage()])
        == 1
    )


def test_reminder_after_failures_replaces_citation_guidance() -> None:
    failed = _result("a", failed=True)

    reminder = build_chat_reminder(
        _context("Answer briefly."),
        [failed],
        [failed],
        enabled=True,
        has_history_citations=True,
    )

    assert reminder is not None
    assert reminder.startswith(SOURCES_UNAVAILABLE_REMINDER)
    assert reminder.endswith("Answer briefly.")
    assert REQUIRE_CITATION_GUIDANCE not in reminder


def test_reminder_after_failures_applies_with_reminders_off() -> None:
    failed = _result("a", failed=True)

    reminder = build_chat_reminder(_context(), [failed], [failed], enabled=False)

    assert reminder == SOURCES_UNAVAILABLE_REMINDER


def test_failed_non_source_tool_adds_no_failure_reminder() -> None:
    failed = ToolResultMessage(
        tool_call_id="image",
        tool_name="generate_image",
        content="failed",
        is_error=True,
    )

    assert not sources_unavailable([failed], [failed])


def test_no_failure_reminder_once_a_source_was_read() -> None:
    worked = _result("a", failed=False)
    failed = _result("b", failed=True)

    reminder = build_chat_reminder(_context(), [worked, failed], [failed], enabled=True)

    assert reminder is None or SOURCES_UNAVAILABLE_REMINDER not in reminder


def test_notice_leads_the_answer_live_and_after_reload() -> None:

    settings = message_presentation(
        ChatMessageMetadata(source_notice=SOURCES_UNAVAILABLE_NOTICE)
    )
    assert isinstance(settings, MessageRendering)
    message = AssistantMessage(content=[TextContent(text="It is a hash tree.")])
    expected = SOURCES_UNAVAILABLE_NOTICE + "\n\nIt is a hash tree."

    live = MessageRenderer(settings, {}, ResponseLayout())
    output = live.consume(TextDeltaEvent(content_index=0, text="It is "))
    output += live.consume(TextDeltaEvent(content_index=0, text="a hash tree."))
    output += live.complete(message)
    saved = MessageRenderer(settings, {}, ResponseLayout())
    restored = saved.complete(message)

    def streamed(packets: list[Packet]) -> str:
        return "".join(
            p.obj.content for p in packets if isinstance(p.obj, AgentResponseDelta)
        )

    assert live.answer == saved.answer == expected
    assert streamed(output) == streamed(restored) == expected
    # The transcript the model sees later is unchanged.
    assert message.text == "It is a hash tree."


def test_no_notice_without_the_flag() -> None:

    renderer = MessageRenderer(
        message_presentation(ChatMessageMetadata()), {}, ResponseLayout()
    )
    renderer.complete(AssistantMessage(content=[TextContent(text="Answer.")]))
    assert renderer.answer == "Answer."
