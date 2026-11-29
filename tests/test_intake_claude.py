"""Step 7a: the Claude reading model, its daily cap, and the intake eval's own rules.

No test calls the real API: the client is replaced by a stand-in.
"""

import json
from types import SimpleNamespace

import pytest

from quote_desk.core.quote import RFQRequest
from quote_desk.evals.intake_eval import build_set, score_case
from quote_desk.intake.claude import ClaudeLLM, GatedLLM
from quote_desk.intake.extract import extract
from quote_desk.intake.llm import FakeLLM
from quote_desk.products.families import EnclosureConfig

ANSWER = {"lines": [{"family": "transformer", "quantity": 2, "config": {"kva": 75.0}}]}


class StandIn:
    """Answers like the Messages API would, without a network."""

    def __init__(self, text: str, stop: str = "end_turn") -> None:
        self.text, self.stop, self.calls = text, stop, 0

    def create(self, **kwargs):
        self.calls += 1
        assert kwargs["model"] == "claude-haiku-5-5" and "tools" not in kwargs  # it only reads
        return SimpleNamespace(
            stop_reason=self.stop,
            content=[SimpleNamespace(type="text", text=self.text)],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
        )


def claude_with(text: str, stop: str = "end_turn") -> ClaudeLLM:
    llm = ClaudeLLM(api_key="test-key")
    llm.client = SimpleNamespace(messages=StandIn(text, stop))
    return llm


def test_claude_answer_in_a_code_fence_is_read_and_costed():
    llm = claude_with("```json\n" + json.dumps(ANSWER) + "\n```")
    result = extract(llm, "2 x 75 kva transformer")
    assert result.attempts == 1 and result.request.lines[0].quantity == 2
    assert llm.last_usage["usd"] == pytest.approx((1000 * 0.10 + 200 * 0.50) / 1e6)


def test_a_refusal_is_treated_as_an_invalid_answer_and_re_asked():
    llm = claude_with("anything", stop="refusal")
    with pytest.raises(Exception, match="no valid extraction"):
        extract(llm, "x")
    assert llm.client.messages.calls == 3  # first try + 2 re-asks


def test_past_the_daily_cap_the_rules_model_answers():
    inner = claude_with(json.dumps(ANSWER))
    gated = GatedLLM(inner, daily_limit=1)
    assert json.loads(gated.complete("", "<email>\n2 x 75 kva\n</email>", {}))["lines"]
    gated.complete("", "<email>\n10 enclosures 24x20x8\n</email>", {})
    assert inner.client.messages.calls == 1  # the second call never reached the API


def test_enclosure_sizes_are_normalized_in_code():  # eval error analysis: "16x12x6 in"
    assert EnclosureConfig(size="16 X 12 X 6 po").size == "16x12x6"
    with pytest.raises(ValueError):
        EnclosureConfig(size="big")


def test_the_eval_set_is_fixed_and_its_labels_only_hold_what_the_email_says():
    cases = build_set(11)
    assert [c["body"] for c in cases] == [c["body"] for c in build_set(11)]
    assert build_set(11)[0]["body"] != build_set(99)[0]["body"]  # held-out differs
    for case in cases:
        for line in case["lines"]:
            if line["family"] == "transformer":
                assert f"{line['config']['kva']:g}" in case["body"]
            for opt in ("primary_v", "k_factor"):
                value = line["config"].get(opt)
                if value is not None:
                    assert str(value) in case["body"], (case["id"], opt)


def test_scoring_counts_wrong_missed_and_invented_fields():
    case = {"lines": [{"family": "transformer", "quantity": 2,
                       "config": {"kva": 75.0, "winding": None, "phase": 3}}]}  # fmt: skip
    read = RFQRequest.model_validate(
        {
            "lines": [
                {
                    "family": "transformer",
                    "quantity": 2,
                    "config": {"kva": 75.0, "winding": "copper", "phase": None},
                }
            ]
        }  # fmt: skip
    )
    scored = score_case(case, read)
    assert (scored["correct"], scored["invented"], scored["missed"], scored["wrong"]) == (
        3,
        1,
        1,
        0,
    )
    assert not scored["exact"]
    assert score_case(case, None)["missed"] == 4  # nothing read: family, qty, kva, phase missed


def test_the_fake_still_needs_no_key():
    assert FakeLLM().name == "fake"



def test_a_line_read_but_not_asked_for_counts_as_invented():  # audit 7a #3
    case = {"lines": [{"family": "transformer", "quantity": 2, "config": {"kva": 75.0}}]}
    read = RFQRequest.model_validate({"lines": [
        {"family": "transformer", "quantity": 2, "config": {"kva": 75.0}},
        {"family": "enclosure", "quantity": 5, "config": {"size": "24x20x8"}},
    ]})  # fmt: skip
    scored = score_case(case, read)
    assert scored["invented"] == 3 and not scored["exact"]  # family, quantity, size


def test_a_missing_line_earns_nothing_for_its_unstated_options():  # audit 7a #3
    case = {"lines": [{"family": "transformer", "quantity": 2,
                       "config": {"kva": 75.0, "winding": None}}]}  # fmt: skip
    scored = score_case(case, None)
    assert scored["correct"] == 0 and scored["missed"] == 3


def test_the_size_check_refuses_garbage():  # audit 7a #5
    for bad in ("abc 1 2 3", "0x0x0", "-5x3x2", "24x20x8x1"):
        with pytest.raises(ValueError):
            EnclosureConfig(size=bad)


def test_the_log_names_the_rules_model_once_the_cap_is_reached():  # audit 7a #1
    gated = GatedLLM(claude_with(json.dumps(ANSWER)), daily_limit=0)
    gated.complete("", "<email>\n2 x 75 kva\n</email>", {})
    assert gated.name == "rules (daily limit reached)"


def test_cost_adds_up_every_attempt():  # audit 7a #6
    llm = claude_with("not json")
    with pytest.raises(Exception, match="no valid extraction"):
        extract(llm, "x")
    assert llm.total_usd == pytest.approx(3 * (1000 * 0.10 + 200 * 0.50) / 1e6)
