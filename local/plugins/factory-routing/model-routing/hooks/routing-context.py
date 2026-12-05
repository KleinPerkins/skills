#!/usr/bin/env python3
"""Attach routing context to a submitted work request without running any tools."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import time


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
CLOUD_ACTIVATION = "Use Codex-first cloud routing for this session."
CLOUD_OPT_IN_SECONDS = 12 * 60 * 60
PROJECT_MODEL_SETTINGS = {
    "model", "modelProviders", "modelFallbacks", "customModels", "subagentModelSettings",
    "missionModelSettings", "missionOrchestratorModel", "compactionModel",
}


def read_json(path):
    return json.loads(path.read_bytes())


def selected_profile(cwd, user_dir):
    try:
        selections = read_json(user_dir / "routing-profiles.json")
    except FileNotFoundError:
        return "baseline"
    if not isinstance(selections, dict) or any(
        not isinstance(root, str) or not Path(root).is_absolute()
        or not isinstance(profile, str) or profile not in ("baseline", "codex-deepseek")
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
    plugin = Path(__file__).resolve().parents[1]
    profile = read_json(plugin / "codex-deepseek.json")
    model = profile["model"]
    model_id = model["id"]
    helper = shlex.join(("/usr/bin/python3", "-I", "-B", str(plugin / "provider-gateway.py"), "credential"))
    names = ("settings.json", "settings.local.json")
    personal_settings = [factory_settings(user_dir / name) for name in names]
    project_settings = [factory_settings(project / ".factory" / name) for name in names]
    for settings in project_settings:
        native_defaults = settings.get("sessionDefaultSettings", {})
        if any(settings.get(key) for key in PROJECT_MODEL_SETTINGS) or (
            isinstance(native_defaults, dict)
            and any(native_defaults.get(key) for key in ("model", "specModeModel"))
        ):
            raise ValueError("Remove project-level model overrides before starting the selected cloud profile")
    rows = [row for row in configured_models(personal_settings) if row.get("id") == model_id]
    if (len(rows) != 1 or any(rows[0].get(key) != value for key, value in model.items())
            or rows[0].get("apiKeyHelper") != helper or rows[0].get("apiKey")
            or rows[0].get("extraHeaders") or rows[0].get("extraArgs") or rows[0].get("useInRouter")):
        raise ValueError(f"Register the installed Codex-first gateway as {model_id} in Factory Settings")
    if any(model_id in settings.get("modelFallbacks", {}) for settings in (*personal_settings, *project_settings)):
        raise ValueError(f"Remove the Factory fallback mapping for {model_id}; the local gateway owns failover")
    native = ", ".join(profile["native"])
    roles = "\n".join(f"- {droid}" for droid in profile["roles"])
    return (
        "Routing profile: codex-deepseek. Carry this profile and the gateway model "
        "into each Mission feature, native validator, and Workstream agent. Native actor models "
        "are configured in Factory's own Mission or Workstream controls. Confirm that every "
        "native actor has the gateway selected before dispatch. If any selection is unknown "
        "or different, stop and surface the specific configuration gap. For each request the gateway tries "
        "OpenAI Codex first, then DeepSeek on an eligible provider failure. "
        "Keep the gateway model through recovery. If both providers fail, report the "
        "blocker and preserve any partial work. Use no other model or provider.\n"
        f"Native roles ({native}): {model_id}.\n"
        f"Specialist droids ({model_id}):\n{roles}\n"
        "For classification, call routing-cloud-classifier with generic role and complexity signals. "
        "Run independent candidate review with routing-cloud-review. Read route-work for the workflow."
    )


def context_for(event, user_dir):
    profile = selected_profile(event.get("cwd"), user_dir)
    if profile == "baseline":
        mission = MISSION_CONTEXT.format(model_selection="Preserve Mission model defaults.")
        return "\n\n".join((COMMON_CONTEXT, mission, WORKSTREAM_CONTEXT, BASELINE_CONTEXT))
    if CLOUD_EXCLUSION.search(event["prompt"]):
        raise ValueError("This assignment excludes cloud inference. Select the baseline routing profile first.")
    project = Path(event["cwd"]).resolve()
    context = cloud_context(user_dir, project)
    require_cloud_choice(event, user_dir, project)
    mission = MISSION_CONTEXT.format(
        model_selection="Check the profile's native Mission model selections before starting features."
    )
    return "\n\n".join((COMMON_CONTEXT, mission, WORKSTREAM_CONTEXT, context))


def cloud_record(event, user_dir, project):
    # Factory supplies the session ID and transcript path to its lifecycle hooks.
    session = event.get("session_id")
    transcript = event.get("transcript_path")
    if (not isinstance(session, str) or not session.strip()
            or not isinstance(transcript, str) or not Path(transcript).is_absolute()):
        raise ValueError("Factory did not supply a session identity for the cloud profile")
    marker = hashlib.sha256(f"{project}\0{session}\0{transcript}".encode()).hexdigest()
    return user_dir / "routing-session-opt-ins" / marker


def check_private_directory(directory):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Factory routing opt-ins must reside in a private directory")


def require_cloud_choice(event, user_dir, project):
    """The project opts in to availability; an operator starts each cloud session."""
    record = cloud_record(event, user_dir, project)
    activating = event["prompt"].lstrip().startswith(CLOUD_ACTIVATION)
    if activating:
        record.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        check_private_directory(record.parent)
        if activating:
            record.unlink(missing_ok=True)
            descriptor = os.open(record, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(descriptor)
        info = record.lstat()
    except FileNotFoundError:
        raise ValueError(f"Start this cloud session explicitly with: {CLOUD_ACTIVATION} Then give the assignment.") from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Invalid Factory routing session opt-in")
    if not 0 <= time.time() - info.st_mtime < CLOUD_OPT_IN_SECONDS:
        record.unlink(missing_ok=True)
        raise ValueError(f"Cloud routing opt-in expired. Start it explicitly with: {CLOUD_ACTIVATION}")


def clear_cloud_choice(event, user_dir):
    cwd = event.get("cwd")
    directory = user_dir / "routing-session-opt-ins"
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not directory.exists():
        return
    check_private_directory(directory)
    record = cloud_record(event, user_dir, Path(cwd).resolve())
    record.unlink(missing_ok=True)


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
        prompt = prompt.lstrip()
        if prompt.startswith(CLOUD_ACTIVATION):
            return prompt[len(CLOUD_ACTIVATION):].lstrip()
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
    user_dir = Path.home() / ".factory"
    hook = event.get("hook_event_name") if isinstance(event, dict) else None
    if hook == "SessionEnd" or (hook == "SessionStart" and event.get("source") in ("startup", "resume", "clear")):
        try:
            if hook == "SessionEnd" or selected_profile(event.get("cwd"), user_dir) == "codex-deepseek":
                clear_cloud_choice(event, user_dir)
        except (ValueError, OSError) as err:
            message = f"Factory cloud opt-in cleanup failed: {err}"
            if hook == "SessionStart" and (user_dir / "routing-session-opt-ins").exists():
                output = {"continue": False, "stopReason": message}
            else:
                print(message, file=sys.stderr)
    elif hook == "UserPromptSubmit" and requested_work(work_prompt(event.get("prompt"))):
        try:
            context = context_for(event, user_dir)
        except (ValueError, OSError) as error:
            output = {"decision": "block", "reason": f"Factory routing profile: {error}"}
        else:
            output = {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                            "additionalContext": context}}
    print(json.dumps(output))


if __name__ == "__main__":
    main()
