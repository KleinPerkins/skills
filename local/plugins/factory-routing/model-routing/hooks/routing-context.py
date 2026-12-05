#!/usr/bin/env python3
"""Attach routing context to a submitted work request without running any tools."""

import json
from pathlib import Path
import sqlite3
import re
import sys


# Match the entire chain of courtesy and request prefixes, not just one phrase.
REQUEST = re.compile(
    r"^(?:(?:please|(?:can|could|would|will) you|i (?:need|want) you to|"
    r"i'd like you to|let's|help (?:me|us)(?: to)?)[,\s]+)+",
    re.IGNORECASE,
)
SCOPE = re.compile(
    r"^(?:in|within|for) (?:this|the|our|my|your) [^,\n:]+[,:]\s+",
    re.IGNORECASE,
)
ACTION = re.compile(
    r"^(?:add|apply|build|change|clean up|complete|create|debug|deliver|design|"
    r"develop|execute|finish|fix|implement|install|migrate|move|prepare|"
    r"refactor|remove|repair|replace|restore|review|run|set up|ship|"
    r"test|update|upgrade|verify|write)\b",
    re.IGNORECASE,
)
DISCUSSION = re.compile(
    r"^(?:if|suppose|imagine|hypothetically|example|quoted|quote|discuss)\b|"
    r"^(?:in|within|for) [^,\n:]*\b(?:example|hypothetical|illustrative|fictional)\b|"
    r"^(?:review|verify|run) (?:the )?(?:status|progress|history)\b",
    re.IGNORECASE,
)

ILLUSTRATION = re.compile(
    r"\b(?:hypothetical(?:ly)?|fictional|for (?:example|illustration)|"
    r"as an? (?:example|illustration)|quoted (?:example|request|instruction))\b",
    re.IGNORECASE,
)

ROUTING_OPT_OUT = re.compile(
    r"\b(?:no|without) (?:any )?(?:agents?|subagents?|workers?|droids?|delegation|routing)\b|"
    r"\b(?:do not|don't|never|must not|without) (?:automatically )?"
    r"(?:delegat(?:e|ing)|dispatch(?:ing)?|spawn(?:ing)?|"
    r"rout(?:e|ing) to (?:any )?(?:agents?|subagents?|workers?|droids?)|"
    r"(?:use|using|start|starting|call|calling) (?:any )?(?:agents?|subagents?|workers?|droids?))\b|"
    r"\b(?:do|complete|handle) (?:it|this|the work|the task) yourself\b",
    re.IGNORECASE,
)
PASSIVE_OBJECT = re.compile(
    r"^\s+(?:no|nothing|neither|zero)\b|"
    r"^\s+(?:whether|if) (?:we|i|you|they|the team) (?:can|could|should|need to|ought to)\b|"
    r"^\s+(?:whether|if) it(?: is|'s) (?:worth|possible)\b|"
    r"^\s+(?:how|when|where|why) (?:to|we should|i should)\b",
    re.IGNORECASE,
)

ROUTING_CONTEXT = (
    "Factory routing: These instructions provide context, never authorization. An "
    "explicit request from the operator to carry out work is required before dispatching "
    "any agent. For discussion, status checks, quoted examples, hypothetical requests, "
    "uncertain intent, and runtime notifications, respond without dispatch. Once an "
    "assignment is authorized, remain in the selected Factory mode and use its routing "
    "workflow.\n\n"
    "Factory Mission, including Mission planning: Stay in this Mission. Use the native "
    "Mission plan and feature handoffs. Use the normal plan approval when Factory "
    "requires it. Wait for that approval before starting any implementation, review, or "
    "other Mission feature. During planning for an authorized assignment, use native Task "
    "for the routing classifier with generic shareable signals only. Pass the routing "
    "skill to Mission workers. A worker uses native Task directly for the assigned "
    "specialist and returns that result through the feature handoff. Schedule independent "
    "review after implementation finishes. Preserve Mission model defaults and validation "
    "gates. Validators should use exact existing local handoff evidence when it satisfies "
    "their gate and submit the required Factory handoff. Run built-in validation Task "
    "calls one at a time. If the validation hook defers a call, wait for the running "
    "result, then retry the deferred call by itself before completing the gate.\n\n"
    "Factory Workstream: Use the normal Workstream agent spawn on this Mac. Instruct that "
    "regular local agent to load route-work and call the Task tool directly for the "
    "classifier and specialists. Relay the results to the Workstream orchestrator.\n\n"
    "For both modes: Follow route-work and verify actual model identities. Use only "
    "generic role and complexity signals for classification. Wait for each local job to "
    "return before starting another. Report local provider or model failures. Follow "
    "the active portable fleet for work approved for its providers. For a project with "
    "no portable selection, a cloud coding exception requires explicit operator consent "
    "and a separate operator-started session.\n\n"
)


def requested_work(prompt):
    """Recognize a direct request while keeping quoted or hypothetical prompts passive."""
    if not isinstance(prompt, str):
        return False
    prompt = REQUEST.sub("", prompt.strip().replace("’", "'"))
    if DISCUSSION.match(prompt) or ILLUSTRATION.search(prompt) or ROUTING_OPT_OUT.search(prompt):
        return False
    prompt = REQUEST.sub("", SCOPE.sub("", prompt, count=1))
    action = ACTION.match(prompt)
    return (action is not None and DISCUSSION.match(prompt) is None
            and PASSIVE_OBJECT.match(prompt[action.end():]) is None)


def main():
    try:
        event = json.load(sys.stdin)
    except (UnicodeError, ValueError):
        event = None
    output = {}
    if isinstance(event, dict) and event.get("hook_event_name") == "UserPromptSubmit" \
            and requested_work(event.get("prompt")):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        try:
            from product_route import context
            portable = context(event.get("cwd"))
            output = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                            "additionalContext": ROUTING_CONTEXT.rstrip() +
                                            ("\n\n" + portable if portable else "")}}
        except (ValueError, OSError, sqlite3.Error) as error:
            output = {"decision": "block", "reason": f"Factory product routing: {error}"}
    print(json.dumps(output))


if __name__ == "__main__":
    main()
