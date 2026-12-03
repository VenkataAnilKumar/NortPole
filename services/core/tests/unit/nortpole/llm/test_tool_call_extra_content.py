"""Gemini's OpenAI-compatible API signs each tool call with a thought_signature in
``extra_content`` and refuses the next request in the turn unless it comes back.
"""

from litellm.types.utils import ModelResponseStream as LiteLLMModelResponseStream

from nortpole.llm.interfaces import LLMConfig
from nortpole.llm.model_request import serialize_request
from nortpole.llm.model_response import (
    ChatCompletionMessageToolCall,
    Choice,
    Message,
    MessageAccumulator,
    ModelResponse,
    ResponseFunctionCall,
    from_litellm_model_response_stream,
    to_assistant_message,
)
from nortpole.llm.models import (
    AssistantMessage,
    GenerationRequest,
    ToolCall,
    ToolCallEndEvent,
    ToolResultMessage,
    UserMessage,
)

SIGNATURE = {"google": {"thought_signature": "EqQBCqEB-signed"}}


def _config(model_name: str) -> LLMConfig:
    return LLMConfig(
        model_provider="openai",
        model_name=model_name,
        temperature=0,
        max_input_tokens=4096,
    )


def _gemini_chunk() -> LiteLLMModelResponseStream:
    # The shape LiteLLM yields for gemini-3.5-flash-lite on the OpenAI-compatible endpoint.
    return LiteLLMModelResponseStream(
        id="r",
        created=1,
        model="gemini-3.5-flash-lite",
        choices=[
            {
                "index": 0,
                "delta": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "index": 0,
                            "type": "function",
                            "function": {
                                "name": "lookup",
                                "arguments": '{"title":"Merkle_tree"}',
                            },
                            "extra_content": SIGNATURE,
                        }
                    ],
                },
            }
        ],
    )


def test_streamed_tool_call_keeps_its_signature() -> None:
    accumulator = MessageAccumulator()
    accumulator.add(from_litellm_model_response_stream(_gemini_chunk()))
    events = accumulator.end()
    ends = [event for event in events if isinstance(event, ToolCallEndEvent)]
    assert len(ends) == 1
    assert ends[0].tool_call.extra_content == SIGNATURE
    assert ends[0].tool_call.arguments == {"title": "Merkle_tree"}


def test_complete_response_tool_call_keeps_its_signature() -> None:
    response = ModelResponse(
        id="r",
        created="1",
        choice=Choice(
            finish_reason="tool_calls",
            message=Message(
                tool_calls=[
                    ChatCompletionMessageToolCall(
                        id="call_1",
                        function=ResponseFunctionCall(name="lookup", arguments="{}"),
                        extra_content=SIGNATURE,
                    )
                ]
            ),
        ),
    )
    message = to_assistant_message(response, GenerationRequest())
    assert message.tool_calls[0].extra_content == SIGNATURE


def _history() -> GenerationRequest:
    return GenerationRequest(
        messages=[
            UserMessage(content="Look it up"),
            AssistantMessage(
                content=[
                    ToolCall(
                        id="call_1",
                        name="lookup",
                        arguments={"title": "Merkle_tree"},
                        extra_content=SIGNATURE,
                    )
                ]
            ),
            ToolResultMessage(
                tool_call_id="call_1", tool_name="lookup", content="A hash tree."
            ),
        ]
    )


def _sent_calls(model_name: str) -> list[dict]:
    messages, _ = serialize_request(_history(), _config(model_name))
    dumped = [
        message.model_dump(mode="json", exclude_none=True) for message in messages
    ]
    return [call for message in dumped for call in message.get("tool_calls", [])]


def test_signature_goes_back_to_gemini() -> None:
    (call,) = _sent_calls("gemini-3.5-flash-lite")
    assert call["extra_content"] == SIGNATURE


def test_signature_is_not_sent_to_other_models() -> None:
    # For example after switching from Gemini to another model mid-conversation.
    (call,) = _sent_calls("gpt-6-sol")
    assert "extra_content" not in call
