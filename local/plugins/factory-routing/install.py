"""Render and register the approved Factory marketplace without modifying providers."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit


SOURCE = Path(__file__).resolve().parent
MARKET = "factory-routing"
PLUGIN = "model-routing@factory-routing"
LOCAL = {
    "routing-local-simple-code": "LM Studio · qwen/qwen3-coder-30b",
    "routing-local-complex-code": "LM Studio · qwen/qwen3.6-35b-a3b",
    "routing-local-review": "LM Studio · muse-glimmer-30b",
    "routing-local-flint": "LM Studio · flint",
}


def read_json(path):
    return json.loads(path.read_bytes())


def marketplace_manifest(path):
    record = read_json(path / ".factory-plugin/marketplace.json")
    if record.get("name") != MARKET or [entry.get("name") for entry in record.get("plugins", [])] != ["model-routing"]:
        raise ValueError("the existing marketplace must contain only the managed Factory routing plugin")
    return record


def run(argv):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=75)
    if result.returncode:
        raise ValueError(f"Factory command failed ({result.returncode}): {' '.join(argv[1:4])}")
    return result.stdout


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


def host_models(droid, config):
    block = run([droid, "exec", "--help"]).partition("Custom Models:")[2].partition("Model details:")[0]
    configured = read_json(config).get("customModels", [])
    selected = {}
    for role, label in LOCAL.items():
        if not configured_local_model(configured, label):
            raise ValueError(f"Factory's configured provider is not the required local model for {role}")
        ids = [m[1] for line in block.splitlines()
               if (m := re.fullmatch(r"\s*(custom:\S+)\s{2,}(.+?)\s*", line)) and m[2] == label]
        if len(ids) != 1:
            raise ValueError(f"Factory must advertise exactly one local model for {role}")
        selected[role] = ids[0]
    return selected


def payload(source, models):
    marketplace_manifest(source)
    files = {".factory-plugin/marketplace.json": (source / ".factory-plugin/marketplace.json").read_bytes()}
    plugin = source / "model-routing"
    for path in sorted(plugin.rglob("*")):
        if path.is_symlink():
            raise ValueError("routing package contains an unexpected symlink")
        if path.is_file():
            name = path.relative_to(source).as_posix()
            raw = path.read_bytes()
            if path.stem in models and path.parent.name == "droids":
                marker = f"@model:{path.stem}@".encode()
                if raw.count(marker) != 1:
                    raise ValueError("routing package model template is invalid")
                raw = raw.replace(marker, models[path.stem].encode())
            files[name] = raw
    profile = read_json(plugin / "codex-deepseek.json")
    for name, template in profile["roles"].items():
        original = (plugin / "droids" / f"{template}.md").read_text()
        _, frontmatter, instructions = original.split("---", 2)
        if name == "routing-cloud-classifier":
            for target, role in profile["roles"].items():
                instructions = instructions.replace(f"`{role}`", f"`{target}`")
            instructions = instructions.replace(
                "when the operator requests Flint", "for bounded tooling or evidence work")
            instructions = "\n".join(line for line in instructions.split("\n")
                                    if "`routing-cloud-code` only" not in line)
            instructions = instructions.replace(" An ordinary local job can queue.", "")
        for droid, model in ((name, "codex"), (f"{name}-fallback", "flash")):
            model_id = profile["models"][model]["id"]
            metadata = frontmatter.replace(f'name: "{template}"', f'name: "{droid}"')
            metadata = re.sub(r'^model: .+$', f'model: "{model_id}"', metadata, flags=re.M)
            files[f"model-routing/droids/{droid}.md"] = f"---{metadata}---{instructions}".encode()
    return files


def registered(droid, plugin_dir):
    # Factory's supported CLI supplies enablement. Read only the targeted
    # marketplace record because the table can truncate the absolute path.
    listed = run([droid, "plugin", "list", "--scope", "user"])
    rows = [line.split() for line in listed.splitlines() if line.split()[:1] == [PLUGIN]]
    manifests = [read_json(path) for path in (plugin_dir / "known_marketplaces").glob("factory-routing-*.json")]
    records = [row["entry"] for row in manifests if row.get("name") == MARKET]
    if len(rows) > 1 or len(records) > 1 or (rows and not records):
        raise ValueError("Factory routing registration is ambiguous")
    if not records:
        return None, bool(rows)
    source = records[0]["source"]
    if source.get("source") != "local" or not Path(source["path"]).is_absolute():
        raise ValueError("Factory routing marketplace is not a local path")
    if rows and rows[0][1] != "Enabled":
        raise ValueError("Factory routing is disabled; reconcile through Factory before replacing it")
    return Path(source["path"]), bool(rows)


def verify(droid, plugin_dir, marketplace, files):
    path, enabled = registered(droid, plugin_dir)
    if path != marketplace or not enabled:
        raise ValueError("Factory did not retain one enabled routing registration")
    manifests = [read_json(path) for path in (plugin_dir / "installed_plugins").glob("model-routing-factory-routing-user-*.json")]
    rows = [row["entry"] for row in manifests if row.get("pluginId") == PLUGIN]
    if len(rows) != 1 or rows[0]["scope"] != "user":
        raise ValueError("Factory did not retain one user-scope registration")
    cache = Path(rows[0]["installPath"]).resolve(strict=True)
    if not cache.is_relative_to((plugin_dir / "cache").resolve(strict=True)):
        raise ValueError("Factory returned a cache outside its plugin directory")
    for name, want in files.items():
        if name.startswith("model-routing/") and (cache / name.removeprefix("model-routing/")).read_bytes() != want:
            raise ValueError(f"Factory cache differs from the reviewed package: {name}")


def change(droid, plugin_dir, destination):
    previous, installed = registered(droid, plugin_dir)
    if previous == destination and installed:
        return
    if installed:
        run([droid, "plugin", "uninstall", PLUGIN, "--scope", "user"])
    if previous is not None and previous != destination:
        run([droid, "plugin", "marketplace", "remove", MARKET])
    if previous != destination:
        run([droid, "plugin", "marketplace", "add", str(destination)])
    run([droid, "plugin", "install", PLUGIN, "--scope", "user"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--apply", action="store_true")
    action.add_argument("--doctor", action="store_true")
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("an exact reviewed Skills revision is required")
    droid = shutil.which("droid") or "/Applications/Factory.app/Contents/Resources/bin/droid"
    try:
        home = Path.home()
        files = payload(SOURCE, host_models(droid, home / ".factory/settings.json"))
        content_digest = hashlib.sha256(json.dumps({k: hashlib.sha256(v).hexdigest()
                                                    for k, v in files.items()}, sort_keys=True).encode()).hexdigest()
        store = Path.home() / ".local/share/factory-routing"
        plugin_dir = Path.home() / ".factory/plugins"
        selected = store / "releases" / f"{args.revision}-{content_digest}" / MARKET
        if args.doctor:
            verify(droid, plugin_dir, selected, files)
        else:
            selected.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(store / "writer.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not selected.exists():
                    with tempfile.TemporaryDirectory(dir=selected.parent) as work:
                        rendered = Path(work) / "marketplace"
                        for name, data in files.items():
                            path = rendered / name
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(data)
                            path.chmod(0o700 if path.suffix == ".sh" else 0o600)
                        rendered.rename(selected)
                if set(p.relative_to(selected).as_posix() for p in selected.rglob("*") if p.is_file()) != files.keys():
                    raise ValueError("the staged marketplace has unexpected files")
                if any((selected / name).read_bytes() != data for name, data in files.items()):
                    raise ValueError("the staged marketplace differs from its expected bytes")
                before, was_installed = registered(droid, plugin_dir)
                if before is not None and before != selected:
                    marketplace_manifest(before)
                recovery = store / "recovery"
                recovery.mkdir(mode=0o700, exist_ok=True)
                if before != selected:
                    with tempfile.NamedTemporaryFile(prefix=f"{args.revision}-", suffix=".json", mode="w",
                                                     dir=recovery, delete=False) as record:
                        json.dump({"marketplace": str(before) if before else None,
                                   "enabled": was_installed, "successor": str(selected)}, record)
                        record.flush()
                        os.fsync(record.fileno())
                try:
                    change(droid, plugin_dir, selected)
                    verify(droid, plugin_dir, selected, files)
                except (OSError, ValueError, subprocess.SubprocessError):
                    current, enabled = registered(droid, plugin_dir)
                    if was_installed:
                        change(droid, plugin_dir, before)
                    elif current != before:
                        if enabled:
                            run([droid, "plugin", "uninstall", PLUGIN, "--scope", "user"])
                        if current is not None:
                            run([droid, "plugin", "marketplace", "remove", MARKET])
                        if before is not None:
                            run([droid, "plugin", "marketplace", "add", str(before)])
                    raise
        print(f"Verified one enabled Factory routing registration from Skills {args.revision}.")
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Factory routing bootstrap stopped: {error}\n")


if __name__ == "__main__":
    main()
