"""What a model's answer may do to the agent form, whatever it says."""

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from nortpole.error_handling.error_codes import NortPoleErrorCode
from nortpole.error_handling.exceptions import NortPoleError
from nortpole.llm.exceptions import LLMTimeoutError
from nortpole.server.features.persona import drafting
from nortpole.server.features.persona.drafting import (
    MAX_INSTRUCTIONS,
    AgentDraftProposal,
    AgentDraftRequest,
    DraftForm,
    _Library,
    draft_agent,
    too_short_to_draft,
)

_JOB = "Answer questions from employees about travel expenses"
_LIBRARIES = [
    _Library(id=70, name="HR policies", about="Travel rules", attached=False, related=True),
    _Library(id=80, name="Contracts", about="", attached=True),
]
_FULL = {
    "name": "Travel helper", "description": "Answers travel questions.", "instructions": "You answer travel questions.\nBe brief.",
    "starters": ["When are receipts due?"], "template": "none", "libraries": [{"number": 1, "why": "Has the travel rules"}],
    "tools": [{"name": "web_search", "why": "Current rates"}],
}


class _Cache:
    def __init__(self) -> None:
        self.keys: set[str] = set()

    def set_if_absent(self, key: str, _value: Any, ex: int) -> bool:
        assert ex > drafting.TOTAL_S
        return key not in self.keys and not self.keys.add(key)  # type: ignore[func-returns-value]

    def delete(self, key: str) -> None:
        self.keys.discard(key)


class _World:
    def __init__(self) -> None:
        self.answers: list[Any] = []
        self.sent: list[tuple[str, str]] = []
        self.cache, self.commits, self.user = _Cache(), 0, SimpleNamespace(id=uuid4())
        self.config = SimpleNamespace(model_configuration_id=5)

    def invoke(self, request: Any, context: Any) -> SimpleNamespace:
        assert self.commits, "the connection is given back before the model works"
        assert not request.tools and context.total_timeout_s <= drafting.TOTAL_S
        self.sent.append((request.system_prompt, request.messages[0].content))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer if isinstance(answer, str) else json.dumps(answer))

    def commit(self) -> None:
        self.commits += 1

    def ask(self, request: str = _JOB, *answers: Any, **body: Any) -> AgentDraftProposal:
        self.answers = list(answers)
        return draft_agent(AgentDraftRequest(request=request, **body), self.user, self)  # type: ignore[arg-type]


@pytest.fixture()
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    world = _World()
    monkeypatch.setattr(drafting, "get_default_llm", lambda: world)
    monkeypatch.setattr(drafting, "get_cache_backend", lambda: world.cache)
    monkeypatch.setattr(drafting, "check_model_spend_limits", lambda *_: None)
    monkeypatch.setattr(drafting, "enforce_route", lambda *_, **__: None)
    monkeypatch.setattr(drafting, "usable_libraries", lambda *_: _LIBRARIES)
    monkeypatch.setattr(drafting, "usable_tools", lambda *_: ["web_search", "open_url"])
    return world


def _error(world: _World, *answers: Any, **body: Any) -> NortPoleError:
    with pytest.raises(NortPoleError) as e:
        world.ask(_JOB, *answers, **body)
    return e.value


def test_a_description_becomes_a_filled_in_form(world: _World) -> None:
    draft = world.ask(_JOB, _FULL)
    assert (draft.name, draft.starters, draft.questions) == ("Travel helper", ["When are receipts due?"], [])
    assert draft.instructions == "You answer travel questions.\nBe brief."
    assert [(row.id, row.name, row.why, row.related) for row in draft.add_libraries] == [(70, "HR policies", "Has the travel rules", True)]
    assert [(tool.name, tool.why) for tool in draft.add_tools] == [("web_search", "Current rates")]
    assert "1. HR policies: Travel rules" in world.sent[0][1] and "code_interpreter" not in world.sent[0][1]


def test_the_answer_has_no_field_that_shares_publishes_or_picks_a_model() -> None:
    """Adding a field is a decision."""
    assert set(AgentDraftProposal.model_fields) == {
        "questions", "name", "description", "instructions", "starters", "template", "add_libraries", "remove_libraries", "add_tools", "remove_tools",
    }


def test_what_the_person_cannot_use_is_dropped(world: _World) -> None:
    draft = world.ask(_JOB, {
        **_FULL, "is_public": True, "users": ["all"], "publish": True, "verified": True, "model": "gpt",
        "libraries": [{"number": n} for n in (0, -1, 3, 99, True, None, "x", 1, 1)] + ["payroll"],
        "tools": [{"name": "code_interpreter"}, {"name": "send_email"}, {"name": ["web_search"]}, {"name": "open_url"}, 7],
    })
    assert [row.id for row in draft.add_libraries] == [70]
    assert [tool.name for tool in draft.add_tools] == ["open_url"]
    assert not {"is_public", "users", "publish", "verified", "model"} & set(draft.model_dump())


def test_which_words_tie_a_library_to_a_request() -> None:
    words = drafting._words("Ask HR or IT about it, for Travel")
    assert words & drafting._words("HR rules") == {"HR"} and words & drafting._words("travel guide") == {"travel"}
    assert not words & drafting._words("how to use it for you")


def test_a_model_that_lists_every_library_is_not_believed(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_Library(id=n, name=f"L{n}", about="", attached=False, related=n == 2) for n in range(1, 5)]
    monkeypatch.setattr(drafting, "usable_libraries", lambda *_: rows)
    def ids(*numbers: int) -> list[int]:
        return [row.id for row in world.ask(_JOB, {**_FULL, "libraries": [{"number": n} for n in numbers]}).add_libraries]
    assert ids(1, 3) == [1, 3] and ids(1, 2, 3) == [2] and ids(1, 3, 4) == []


def test_instructions_do_not_talk_about_the_form(world: _World) -> None:
    text = "You help.\nUse the meeting-recap template.\nUse the research as a template.\nFollow the letter template."
    assert world.ask(_JOB, {**_FULL, "instructions": text}).instructions == "You help.\nFollow the letter template."


def test_a_new_draft_removes_nothing(world: _World) -> None:
    draft = world.ask(
        _JOB, {**_FULL, "libraries": [], "tools": [], "remove_libraries": [2], "remove_tools": ["web_search"]},
        form={"library_ids": [80, 999], "tools": ["web_search"]},
    )
    assert not (draft.add_libraries or draft.remove_libraries or draft.add_tools or draft.remove_tools)


def test_a_change_touches_only_what_was_asked(world: _World) -> None:
    form = {"name": "Travel helper", "instructions": "You answer.", "library_ids": [80, 999], "tools": ["web_search", "code_interpreter"]}
    draft = world.ask("Use HR, not contracts, and no code", {
        "name": "Travel helper", "add_libraries": [{"number": 1}, {"number": 2}], "remove_libraries": [2, 1, 9],
        "remove_tools": ["code_interpreter", "open_url"],
    }, form=form)
    assert draft.name is None and draft.instructions is None and draft.starters is None
    assert [row.id for row in draft.add_libraries] == [70] and [row.id for row in draft.remove_libraries] == [80]
    assert draft.remove_tools == ["code_interpreter"]
    assert world.ask("Remove it", {"remove_libraries": [0, -1, "0", None]}, form=form).remove_libraries == []
    system, prompt = world.sent[0]
    assert "Requested change: Use HR" in prompt and "You answer." in prompt and "Contracts (in use)" in prompt
    # A library that is attached but out of this person's reach is not in the list, so it is neither named nor removed.
    assert "999" not in prompt and '"questions"' not in system


@pytest.mark.parametrize("answer", ["", "I can't do that.", "[1]", '{"name": "Travel', {**_FULL, "instructions": ""}, {**_FULL, "instructions": "x" * (MAX_INSTRUCTIONS + 1)}])
def test_an_unusable_answer_is_asked_for_once_more(world: _World, answer: Any) -> None:
    assert world.ask(_JOB, answer, _FULL).name == "Travel helper"
    error = _error(world, answer, answer, _FULL)
    assert error.error_code == NortPoleErrorCode.LLM_PROVIDER_ERROR and "Nothing was changed" in error.detail
    assert len(world.answers) == 1 and not world.cache.keys


def test_answers_as_models_write_them(world: _World) -> None:
    text = 'Here it is:\n```json\n{"name": "A  b", "instructions": "You help.\nBe kind.", "starters": ["Hi", "Hi", 4, "' + "x" * 201 + '"]}\n```'
    draft = world.ask(_JOB, text)
    assert (draft.name, draft.instructions, draft.starters) == ("A b", "You help.\nBe kind.", ["Hi"])
    assert world.ask(_JOB, json.dumps(_FULL) + '\n\n[\n "HR policies": "in use"\n]\n[{"name": "web_search"}]').name == "Travel helper"
    assert world.ask(_JOB, {**_FULL, "instructions": ["You help.", "Be kind."]}).instructions == "You help.\nBe kind."
    assert world.ask(_JOB, {**_FULL, "name": "word " * 40}).name == " ".join(["word"] * 12)


@pytest.mark.parametrize(("error", "says"), [(LLMTimeoutError("t"), "too long"), (RuntimeError("secret detail"), "could not be reached")])
def test_a_failed_model_call_is_said_plainly_and_not_repeated(world: _World, error: Exception, says: str) -> None:
    raised = _error(world, error, _FULL)
    assert says in raised.detail and "secret" not in raised.detail
    assert len(world.sent) == 1 and not world.cache.keys


# ---- questions -----------------------------------------------------------------------------------------------------

def test_a_word_or_two_gets_questions_first(world: _World) -> None:
    asked = world.ask("invoices", {"questions": ["Who uses it?", " ", "What for?", "a", "b"]})
    assert asked.questions == ["Who uses it?", "What for?", "a"] and asked.instructions is None
    drafted = world.ask("invoices", _FULL, answers=[{"question": "Who uses it?", "answer": "Finance"}, {"question": "What for?", "answer": " "}])
    assert drafted.name == "Travel helper"
    assert "Question: Who uses it?\nAnswer: Finance" in world.sent[-1][1] and "What for?" not in world.sent[-1][1]


def test_questions_are_asked_once(world: _World) -> None:
    assert world.ask(_JOB, {"questions": ["Which country?"]}).questions == ["Which country?"]
    # Skipping them is an answer too.
    assert world.ask("invoices", {"questions": ["Which country?"]}, _FULL, answers=[]).name == "Travel helper"
    assert world.ask(_JOB, {**_FULL, "questions": ["Which country?"]}).questions == []


def test_what_counts_as_too_short() -> None:
    assert all(too_short_to_draft(text) for text in ("invoices", "HR questions", "  help me! ", "請求書"))
    assert not any(too_short_to_draft(text) for text in (_JOB, "人事規程について質問に答える", "ตอบคำถามพนักงาน"))


# ---- templates -----------------------------------------------------------------------------------------------------

def test_a_template_is_suggested_only_where_it_can_be_set(world: _World) -> None:
    answer = {**_FULL, "template": "research"}
    offered = world.ask(_JOB, answer, may_choose_template=True)
    assert offered.template == "research" and "research: writes" in world.sent[-1][1]
    # Only a suggestion, so the rest still fits a plain agent.
    assert offered.add_tools
    assert world.ask(_JOB, answer).template is None and "Templates:" not in world.sent[-1][1]
    assert world.ask(_JOB, {**answer, "template": "hacker"}, may_choose_template=True).template is None
    assert world.ask(_JOB, answer, may_choose_template=True, form={"instructions": "You help."}).template is None


@pytest.mark.parametrize(("template", "libraries"), [("research", [70]), ("meeting-recap", [])])
def test_a_guided_agent_gets_no_actions(world: _World, template: str, libraries: list[int]) -> None:
    draft = world.ask(_JOB, _FULL, form=DraftForm(template=template))  # type: ignore[arg-type]
    assert draft.add_tools == [] and [row.id for row in draft.add_libraries] == libraries


# ---- limits --------------------------------------------------------------------------------------------------------

def test_long_instructions_are_refused_before_anything_is_sent(world: _World) -> None:
    error = _error(world, _FULL, form={"instructions": "x" * (MAX_INSTRUCTIONS + 1)})
    assert error.error_code == NortPoleErrorCode.INVALID_INPUT and not world.sent


def test_two_drafts_at_a_time(world: _World) -> None:
    world.cache.keys = {f"agent-draft:{world.user.id}:0"}
    assert world.ask(_JOB, _FULL).name and len(world.cache.keys) == 1
    world.cache.keys = {f"agent-draft:{world.user.id}:{n}" for n in range(2)}
    assert _error(world, _FULL).error_code == NortPoleErrorCode.RATE_LIMITED
    assert len(world.cache.keys) == 2 and len(world.sent) == 1


def test_a_blocked_route_sends_nothing(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(_db: Any, model: int, *, actor: Any, purpose: str) -> None:
        assert (model, actor, purpose) == (5, world.user, "agent_draft")
        raise NortPoleError(NortPoleErrorCode.POLICY_BLOCKED, "This route is blocked.")

    monkeypatch.setattr(drafting, "enforce_route", blocked)
    assert _error(world, _FULL).error_code == NortPoleErrorCode.POLICY_BLOCKED and not world.sent
