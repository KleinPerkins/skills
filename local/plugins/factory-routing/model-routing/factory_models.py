"""Check the v1 local model IDs against Factory and its configured loopback providers."""
import json
import re
from urllib.parse import urlsplit


LOCAL = {
    "routing-local-simple-code": "LM Studio · qwen/qwen3-coder-30b",
    "routing-local-complex-code": "LM Studio · qwen/qwen3.6-35b-a3b",
    "routing-local-review": "LM Studio · muse-glimmer-30b",
    "routing-local-flint": "LM Studio · flint",
}

LINKED = {
    "custom:chatgpt/gpt-6-luna": "GPT-6 Luna · ChatGPT",
    "custom:chatgpt/gpt-6.2-sol": "GPT-6.2 Sol · ChatGPT",
    "custom:chatgpt/gpt-5.6-terra": "GPT-5.6 Terra · ChatGPT",
    "custom:chatgpt/gpt-6.2-astra": "GPT-6.2 Astra · ChatGPT",
}


def verify_linked(droid, model, permissions, settings, run, inventories=None):
    """Read Factory's model/tool inventory. Execution keeps the caller's native autonomy."""
    label = LINKED.get(model)
    if not label:
        raise ValueError("unqualified linked deployment")
    configured = json.loads(settings.read_bytes()).get("customModels", [])
    if any(isinstance(row, dict) and (row.get("id") == model or row.get("displayName") == label
           or row.get("model") in (model, model.removeprefix("custom:"))) for row in configured):
        raise ValueError("custom model shadows the linked account binding")
    # Linked models expose file editing as ApplyPatch. Native access during a
    # real task can be narrower than this read-only capability inventory.
    by_action = {"respond": (), "read": ("Read", "LS", "Glob", "Grep"),
                 "edit": ("ApplyPatch",), "execute": ("Execute",)}
    required = {tool for action in permissions for tool in by_action[action]}
    if inventories is None:
        inventories = {}
    if model not in inventories:
        argv = [droid, "exec", "--model", model, "--list-tools", "--auto", "high"]
        listing = run(argv).splitlines()
        if not listing or listing[0] != "Available tools for " + label:
            raise ValueError("linked provider or model differs from the selected profile")
        inventories[model] = {m[1] for line in listing
                              if (m := re.fullmatch(r"\s*• ([^\s]+)(?: \(.+\))? - status: allowed", line))}
    # This is the unfiltered model inventory. The droid declaration and native
    # pre-call guard enforce the assignment's upper bound in the child session.
    if not required <= inventories[model]:
        raise ValueError("linked model cannot apply the declared tool permissions")


def configured_local_model(models, label):
    entries = [row for row in models if isinstance(row, dict) and row.get("displayName") == label]
    if len(entries) != 1:
        return False
    entry = entries[0]
    endpoint = urlsplit(entry.get("baseUrl", ""))
    return (entry.get("model") == label.removeprefix("LM Studio · ")
            and entry.get("provider") == "generic-chat-completion-api"
            and endpoint.scheme in ("http", "https")
            and endpoint.hostname in ("localhost", "127.0.0.1", "::1")
            and endpoint.port is not None
            and endpoint.path.rstrip("/") == "/v1"
            and not (endpoint.username or endpoint.password or endpoint.query or endpoint.fragment))


def host_models(droid, config, run, required=None):
    block = run([droid, "exec", "--help"]).partition("Custom Models:")[2].partition("Model details:")[0]
    configured = json.loads(config.read_bytes()).get("customModels", [])
    selected = {}
    for role in LOCAL if required is None else required:
        label = LOCAL[role]
        if not configured_local_model(configured, label):
            raise ValueError(f"Factory's configured provider is not the required local model for {role}")
        ids = [m[1] for line in block.splitlines()
               if (m := re.fullmatch(r"\s*(custom:\S+)\s{2,}(.+?)\s*", line)) and m[2] == label]
        if len(ids) != 1:
            raise ValueError(f"Factory must advertise exactly one local model for {role}")
        selected[role] = ids[0]
    return selected
