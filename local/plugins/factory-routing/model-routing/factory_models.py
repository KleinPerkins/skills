"""Check the v1 local model IDs against Factory and its configured loopback providers."""
import json
import re
from urllib.parse import urlsplit
from factory_seed import native_tools


def native_runtime(run):
    """Qualify the Mac adapter against the Factory desktop executable it drives."""
    binary = "/Applications/Factory.app/Contents/Resources/bin/droid"
    requirement = 'anchor apple generic and identifier "droid" and certificate leaf[subject.OU] = "SW6TL4V6Q5"'
    run(["/usr/bin/codesign", "--verify", "--strict", "-R=" + requirement, binary])
    if run([binary, "--version"]).strip() != "1.28.0":
        raise ValueError("this Factory routing adapter was qualified with Droid 1.28.0")
    return binary


def literal_patch(script):
    """Extract one static Factory Script input for a single ApplyPatch call."""
    directive, _, body = script.strip().replace("\r\n", "\n").partition("\n")
    match = re.fullmatch(r"// @input: ([a-zA-Z_][a-zA-Z0-9_]{0,31}) <<'([a-zA-Z0-9_]{1,32})'", directive)
    if match is None:
        return None
    patch, delimiter, call = body.partition("\n" + match[2] + "\n")
    expected = (r"\s*(?://[^\r\n]*\n\s*)*text\(\s*await\s+tools\.ApplyPatch"
                r"\(\s*inputs\." + match[1] + r"\s*\)\s*\)\s*;?\s*")
    if delimiter and patch and re.fullmatch(expected, call):
        return patch + "\n"
    return None


def native_script_call(arguments, allowed):
    """Project one literal native tool call onto a fixed Factory Script template."""
    if not isinstance(arguments, dict) or set(arguments) != {"script"}:
        return None
    script = arguments["script"]
    if not isinstance(script, str) or len(script) > 128 * 1024:
        return None
    if "ApplyPatch" in allowed and (patch := literal_patch(script)) is not None:
        encoded = json.dumps(patch, ensure_ascii=True)
        return {"script": f"text(await tools.ApplyPatch({encoded}))"}
    call = re.fullmatch(r"\s*(?://[^\r\n]*[\r\n]+\s*)*text\(\s*await\s+tools\.([A-Za-z]+)\((.*)\)\s*\)\s*;?\s*",
                        script, re.S)
    if not call or call[1] not in allowed:
        return None
    # Droid commonly spells the first property without quotes. Everything
    # after that key must be literal JSON, including all argument values.
    raw = re.sub(r'^\s*\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*:', r'{"\1":', call[2], count=1)
    try:
        values = json.loads(raw)
        if not isinstance(values, dict) and not (call[1] == "ApplyPatch" and isinstance(values, str)):
            return None
        encoded = json.dumps(values, allow_nan=False, ensure_ascii=True)
    except (ValueError, RecursionError):
        return None
    if isinstance(values, dict):
        encoded = f"JSON.parse({json.dumps(encoded)})"
    return {"script": f"text(await tools.{call[1]}({encoded}))"}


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


def verify_linked(droid, model, permissions, settings, run, inventories=None, *, effort=None):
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
    verify_inventory(droid, model, label, "linked-chatgpt", permissions, run, inventories, effort=effort)


DEEPSEEK_FLASH = "custom:DeepSeek-V4.1-Flash-0"
DEEPSEEK = {
    "custom:DeepSeek-V4-Pro-0": (
        "DeepSeek V4 Pro", "deepseek-v4-pro", "generic-chat-completion-api", ("", "/v1")
    ),
    DEEPSEEK_FLASH: (
        "DeepSeek V4.1 Flash", "deepseek-flash", "anthropic", ("/anthropic",)
    ),
}


def deepseek_entries(settings):
    config = json.loads(settings.read_bytes())
    entries = config.get("customModels") if isinstance(config, dict) else None
    if not isinstance(entries, list):
        raise ValueError("Factory custom model settings are invalid")
    return entries


def check_configured_flash(settings):
    """Validate Flash before install when the operator has configured it."""
    entries = deepseek_entries(settings)
    label = DEEPSEEK[DEEPSEEK_FLASH][0]
    if any(isinstance(row, dict) and (row.get("displayName") == label or row.get("id") == DEEPSEEK_FLASH)
           for row in entries):
        deepseek_binding(DEEPSEEK_FLASH, entries)


def check_deepseek_binding(model, settings):
    """Validate the configured DeepSeek destination and return its label and Factory provider."""
    return deepseek_binding(model, deepseek_entries(settings))


def deepseek_binding(model, entries):
    if model not in DEEPSEEK:
        raise ValueError("unqualified DeepSeek deployment")
    label, upstream, provider, paths = DEEPSEEK[model]
    rows = [row for row in entries if isinstance(row, dict)
            and (row.get("displayName") == label or row.get("id") == model)]
    if len(rows) != 1 or rows[0].get("displayName") != label or rows[0].get("id", model) != model:
        raise ValueError("Factory requires one configured DeepSeek model for " + label)
    entry = rows[0]
    url = entry.get("baseUrl")
    endpoint = urlsplit(url if isinstance(url, str) else "")
    if (entry.get("model") != upstream or entry.get("provider") != provider
            or endpoint.scheme != "https" or endpoint.netloc != "api.deepseek.com"
            or endpoint.path.rstrip("/") not in paths or endpoint.query or endpoint.fragment):
        raise ValueError("Factory DeepSeek model or endpoint differs from the selected profile")
    if provider == "anthropic":
        extra_args = entry.get("extraArgs")
        thinking = extra_args.get("thinking") if isinstance(extra_args, dict) else None
        if not isinstance(thinking, dict) or thinking.get("type") != "enabled":
            raise ValueError("Factory DeepSeek Flash requires thinking enabled")
    return label, provider


def verify_deepseek(droid, model, permissions, settings, run, inventories):
    label, _ = check_deepseek_binding(model, settings)
    verify_inventory(droid, model, label, "deepseek", permissions, run, inventories)


def verify_inventory(droid, model, label, provider, permissions, run, inventories, *, effort=None):
    required = set(native_tools(provider, permissions))
    if inventories is None:
        inventories = {}
    key = model if effort is None else (model, effort)
    if key not in inventories:
        argv = [droid, "exec", "--model", model, "--list-tools", "--auto", "high"]
        if effort is not None:
            argv.extend(["--reasoning-effort", effort])
        listing = run(argv).splitlines()
        if not listing or listing[0] != "Available tools for " + label:
            raise ValueError("linked provider or model differs from the selected profile")
        inventories[key] = {
            match[1] for line in listing
            if (match := re.fullmatch(r"\s*• ([^\s]+)(?: \(.+\))? - status: allowed", line))
        }
    available = inventories[key]
    # Keep the v1 editing aliases in linked droids. Factory may expose the
    # same file creation and editing capability as ApplyPatch instead.
    if provider == "linked-chatgpt" and "edit" in permissions:
        if "ApplyPatch" in available:
            required.difference_update(("Create", "Edit"))
        else:
            required.discard("ApplyPatch")
    # The declaration and call guard enforce the child session's upper bound.
    if not required <= available:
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
