"""The authority policy: who may do what, decided from reviewed rules (ADR 14).

Semantics (the same as the Cedar policy language): an action is allowed only if at
least one `permit` rule matches and no `forbid` rule matches. Default deny; forbid wins.
Conditions use a closed set of operators, so the file never runs code.

"Needs a senior" is not a special outcome: it simply means an estimator is forbidden
and a senior is permitted. `bucket()` turns that into the inbox bucket.
"""

import math
import operator
from collections.abc import Callable
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

OPS: dict[str, Callable[[Any, Any], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
    "in": lambda a, b: a in b,
}


# The facts rules may test, and the actions they may govern. A rule naming anything else
# is refused when the policy loads (a typo must never silently disable a rule: audit R1).
CONTEXT_FIELDS = ("margin", "total", "flag_count", "range_width")
ACTIONS = ("quote.approve_send", "followup.approve_send")


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    op: Literal["<", "<=", ">", ">=", "==", "!=", "in"]
    value: Any


class PrincipalMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["human", "agent"]
    roles_in: list[str] | None = None
    roles_not_in: list[str] | None = None


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    effect: Literal["permit", "forbid"]
    principal: PrincipalMatch
    action: str
    when: list[Condition] = []
    reason: str
    source: str  # section of the policy memo


class Pricing(BaseModel):
    validity_days: int
    default_margin: float
    target_margin: dict[str, float]


class Policy(BaseModel):
    version: str
    source_doc: str
    pricing: Pricing
    rules: list[Rule]

    @model_validator(mode="after")
    def known_names_only(self) -> "Policy":
        ids = [r.id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("rule ids must be unique")
        for rule in self.rules:
            if rule.action not in ACTIONS:
                raise ValueError(f"{rule.id}: unknown action {rule.action!r}")
            for cond in rule.when:
                if cond.field not in CONTEXT_FIELDS:
                    raise ValueError(f"{rule.id}: unknown field {cond.field!r}")
        return self


class Principal(BaseModel):
    kind: Literal["human", "agent"]
    role: str


class Decision(BaseModel):
    allowed: bool
    permits: list[str]  # ids of permit rules that matched
    forbids: list[str]  # ids of forbid rules that matched
    reasons: list[str]  # reason + memo section of every forbid that matched


def load_policy(text: str) -> Policy:
    return Policy.model_validate(yaml.safe_load(text))


def principal_matches(match: PrincipalMatch, who: Principal) -> bool:
    if match.kind != who.kind:
        return False
    if match.roles_in is not None and who.role not in match.roles_in:
        return False
    return not (match.roles_not_in is not None and who.role in match.roles_not_in)


def check_context(context: dict[str, Any]) -> None:
    """Every fact a rule may test must be present and a finite number.

    Otherwise a forbid rule could fail to fire (NaN < 0.18 is False) and let a quote
    through: better to refuse to decide at all.
    """
    for name in CONTEXT_FIELDS:
        value = context.get(name)
        if not isinstance(value, int | float) or not math.isfinite(value):
            raise ValueError(f"cannot decide: {name} is missing or not a finite number ({value!r})")


def condition_holds(cond: Condition, context: dict[str, Any]) -> bool:
    return OPS[cond.op](context[cond.field], cond.value)


def rule_matches(rule: Rule, who: Principal, action: str, context: dict[str, Any]) -> bool:
    return (
        rule.action == action
        and principal_matches(rule.principal, who)
        and all(condition_holds(c, context) for c in rule.when)
    )


def decide(policy: Policy, who: Principal, action: str, context: dict[str, Any]) -> Decision:
    """Allowed only if some permit matches and no forbid matches."""
    check_context(context)
    matched = [r for r in policy.rules if rule_matches(r, who, action, context)]
    permits = [r.id for r in matched if r.effect == "permit"]
    forbids = [r for r in matched if r.effect == "forbid"]
    return Decision(
        allowed=bool(permits) and not forbids,
        permits=permits,
        forbids=[r.id for r in forbids],
        reasons=[f"{r.reason} (memo {r.source})" for r in forbids],
    )


def bucket(policy: Policy, context: dict[str, Any]) -> tuple[str, Decision]:
    """Which inbox bucket a draft belongs in, and the decision that explains it."""
    action = "quote.approve_send"
    as_estimator = decide(policy, Principal(kind="human", role="estimator"), action, context)
    if as_estimator.allowed:
        return "ready", as_estimator
    as_senior = decide(policy, Principal(kind="human", role="senior"), action, context)
    if as_senior.allowed:
        return "needs_senior", as_estimator
    return "flagged", as_senior


def target_margin(policy: Policy, segment: str) -> float:
    return policy.pricing.target_margin.get(segment.lower(), policy.pricing.default_margin)
