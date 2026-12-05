#!/usr/bin/env python3
"""Attach routing context to a submitted work request without running any tools."""

import json
from pathlib import Path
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

COMMON_CONTEXT = (
    "Factory routing: These instructions provide context, never authorization. An "
    "explicit request from the operator to carry out work is required before dispatching "
    "any agent. For discussion, status checks, quoted examples, hypothetical requests, "
    "uncertain intent, and runtime notifications, respond without dispatch. Once an "
    "assignment is authorized, remain in the selected Factory mode and use its routing "
    "workflow."
)
MISSION_CONTEXT = (
    "Factory Mission, including Mission planning: Stay in this Mission. Use the native "
    "Mission plan and feature handoffs. Use the normal plan approval when Factory "
    "requires it. Wait for that approval before starting any implementation, review, or "
    "other Mission feature. During planning for an authorized assignment, use native Task "
    "for the routing classifier with generic shareable signals only. Pass the routing "
    "skill to Mission workers. A worker uses native Task directly for the assigned "
    "specialist and returns that result through the feature handoff. Schedule independent "
    "review after implementation finishes. {model_selection} Preserve the validation "
    "gates. Validators should use exact existing handoff evidence when it satisfies "
    "their gate and submit the required Factory handoff. Run built-in validation Task "
    "calls one at a time. If the validation hook defers a call, wait for the running "
    "result, then retry the deferred call by itself before completing the gate."
)
WORKSTREAM_CONTEXT = (
    "Factory Workstream: Use the normal Workstream agent spawn on this Mac. Instruct that "
    "regular local agent to load route-work and call the Task tool directly for the "
    "classifier and specialists. Relay the results to the Workstream orchestrator."
)
BASELINE_CONTEXT = (
    "For both modes: Follow route-work and verify actual model identities. Use only "
    "generic role and complexity signals for classification. Wait for each local job to "
    "return before starting another. Report local provider or model failures. A cloud "
    "coding exception requires explicit operator consent and a separate operator-started "
    "session."
)


CLOUD_EXCLUSION = re.compile(
    r"\b(?:local[- ]only|on[- ]device only|no cloud|without cloud|"
    r"(?:do not|don't|never) (?:use|send|route to) (?:the )?(?:cloud|OpenAI|DeepSeek))\b",
    re.IGNORECASE,
)


def read_json(path):
    return json.loads(path.read_bytes())


def selected_profile(cwd, user_dir):
    try:
        selections = read_json(user_dir / "routing-profiles.json")
    except FileNotFoundError:
        return "baseline"
    if not isinstance(selections, dict) or any(
        not Path(root).is_absolute() or profile not in ("baseline", "codex-deepseek")
        for root, profile in selections.items()
    ):
        raise ValueError("routing-profiles.json must map absolute project roots to routing profile names")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ValueError("Factory did not supply an absolute routing directory")
    return selections.get(str(Path(cwd).resolve()), "baseline")


def factory_settings(path):
    try:
        settings = read_json(path)
    except FileNotFoundError:
        return {}
    if (not isinstance(settings, dict) or not isinstance(settings.get("customModels", []), list)
            or not isinstance(settings.get("modelFallbacks", {}), dict)):
        raise ValueError("Factory settings require a customModels list and a modelFallbacks object")
    return settings


def configured_models(settings):
    return [row for config in settings for row in config.get("customModels", []) if isinstance(row, dict)]


def cloud_context(user_dir, project):
    profile_path = Path(__file__).resolve().parents[1] / "codex-deepseek.json"
    profile = read_json(profile_path)
    names = ("settings.json", "settings.local.json")
    personal_settings = [factory_settings(user_dir / name) for name in names]
    project_settings = [factory_settings(project / ".factory" / name) for name in names]
    personal = configured_models(personal_settings)
    project_models = configured_models(project_settings)
    for expected in profile["models"].values():
        model_id = expected["id"]
        if any(row.get("id") == model_id for row in project_models):
            raise ValueError(f"Remove the project override for {model_id} and use the personal registration")
        rows = [row for row in personal if row.get("id") == model_id]
        if len(rows) != 1 or any(
            rows[0].get(key) != expected[key] for key in ("model", "provider", "baseUrl")
        ) or not (rows[0].get("apiKey") or rows[0].get("apiKeyHelper")):
            raise ValueError(f"Configure one direct custom model for {model_id} in Factory Settings")
    primary, fallback = next(iter(profile["modelFallbacks"].items()))
    for settings in (*personal_settings, *project_settings):
        mapping = settings.get("modelFallbacks", {})
        if (primary in mapping and mapping[primary] != fallback) or fallback in mapping:
            raise ValueError(f"Keep only the cloud profile fallback from {primary} to {fallback}")
    if not any(settings.get("modelFallbacks", {}).get(primary) == fallback for settings in personal_settings):
        raise ValueError(f"Set the personal Factory modelFallbacks mapping from {primary} to {fallback}")
    native = ", ".join(profile["native"])
    roles = "\n".join(f"- {droid} → {droid}-fallback" for droid in profile["roles"])
    return (
        "Routing profile: codex-deepseek. Pass this profile name and these model assignments "
        "to each spawned agent, Mission feature and validator handoff. Start every role "
        "with OpenAI Codex under the operator's API key. DeepSeek is the sole provider fallback. "
        "Confirm Factory's native actor selections before dispatching. Use the paired fallback "
        "droid only after a confirmed Codex provider failure, if Factory has not already used "
        "DeepSeek and the failed run's state is accounted for. Report the actual model and "
        "trigger. Keep any recovery inside the selected Factory mode and preserve its approvals.\n"
        f"Native roles ({native}): {primary} first, {fallback} only for provider failure.\n"
        f"Specialist droids ({primary} first, paired {fallback} retry):\n{roles}\n"
        "For classification, call routing-cloud-classifier with generic role and complexity signals. "
        "Run independent candidate review with routing-cloud-review. Read route-work for the workflow."
    )


def context_for(event, user_dir):
    profile = selected_profile(event.get("cwd"), user_dir)
    if profile == "codex-deepseek":
        if CLOUD_EXCLUSION.search(event["prompt"]):
            raise ValueError("This assignment excludes cloud inference. Select the baseline routing profile first.")
        routing = cloud_context(user_dir, Path(event["cwd"]).resolve())
        native = "Check the profile's native Mission model selections before starting features."
    else:
        routing = BASELINE_CONTEXT
        native = "Preserve Mission model defaults."
    return "\n\n".join((COMMON_CONTEXT, MISSION_CONTEXT.format(model_selection=native),
                        WORKSTREAM_CONTEXT, routing))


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


def work_prompt(prompt):
    if isinstance(prompt, str):
        match = re.fullmatch(r"\s*/route-work\s+(.+)", prompt, flags=re.S)
        if match:
            return match[1]
    return prompt


def main():
    try:
        event = json.load(sys.stdin)
    except (UnicodeError, ValueError):
        event = None
    output = {}
    if isinstance(event, dict) and event.get("hook_event_name") == "UserPromptSubmit" \
            and requested_work(work_prompt(event.get("prompt"))):
        try:
            context = context_for(event, Path.home() / ".factory")
        except (ValueError, OSError) as error:
            output = {"decision": "block", "reason": f"Factory routing profile: {error}"}
        else:
            output = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                            "additionalContext": context}}
    print(json.dumps(output))


if __name__ == "__main__":
    main()
