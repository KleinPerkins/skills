"""Render and register the approved Factory marketplace without modifying providers."""
import argparse
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import sys


SOURCE = Path(__file__).resolve().parent
MARKET = "factory-routing"
PLUGIN = "model-routing@factory-routing"
RELEASE_DIRS = ("local/plugins/factory-routing", "local/tools/product-routing")
sys.path.insert(0, str(SOURCE))
sys.path.insert(0, str(SOURCE / "model-routing"))
import factory_models
import factory_seed
import selector_install

LOCAL = factory_models.LOCAL
configured_local_model = factory_models.configured_local_model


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


def host_models(droid, config):
    return factory_models.host_models(droid, config, run)


def verify_release(source, checkout, revision):
    """Verify the installer is reading the exact published export before writing."""
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", str(checkout), *args],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)

    origin = git("remote", "get-url", "origin").decode().strip()
    if origin not in ("git@github.com:KleinPerkins/skills.git", "https://github.com/KleinPerkins/skills.git"):
        raise ValueError("Factory routing requires the public Skills checkout")
    for ref in ("HEAD", "refs/remotes/origin/main"):
        if git("rev-parse", "--verify", ref).decode().strip() != revision:
            raise ValueError("Factory routing requires the selected published Skills main revision")

    root = source.parents[2]
    expected = set()
    archive = git("archive", revision, "--", *RELEASE_DIRS)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as release:
        for member in release:
            if member.isdir():
                continue
            path = root / member.name
            if (not member.isfile() or path.is_symlink() or not path.is_file()
                    or path.read_bytes() != release.extractfile(member).read()):
                raise ValueError(f"Factory routing export differs from the selected revision: {member.name}")
            expected.add(member.name)
    actual = set()
    for folder in RELEASE_DIRS:
        for path in (root / folder).rglob("*"):
            if path.is_symlink():
                raise ValueError("Factory routing export contains an unexpected symlink")
            if path.is_file():
                actual.add(path.relative_to(root).as_posix())
    if actual != expected:
        raise ValueError("Factory routing export contains unexpected or missing files")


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
    # Package the canonical tool from this same reviewed export. Factory's
    # cache is a release projection; the editable source lives on the tool shelf.
    core = factory_seed.tool_directory(source / "model-routing")
    for folder in ("runtime", "definitions"):
        paths = sorted((core / folder).glob("*.py" if folder == "runtime" else "*.json"))
        if not paths or any(not p.is_file() or p.is_symlink() for p in paths):
            raise ValueError(f"incomplete product-routing {folder} export")
        for path in paths:
            files[f"model-routing/product-routing/{folder}/{path.name}"] = path.read_bytes()
    catalog = factory_seed.baseline(source, core / "definitions")
    for target, model in models.items():
        catalog["deployments"][target + "@1"]["model"] = model
    for target in sorted(factory_seed.generated_targets(catalog)):
        files[f"model-routing/droids/{target}.md"] = factory_seed.product_droid(catalog, target)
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
    parser.add_argument("--source-repo", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("an exact reviewed Skills revision is required")
    droid = shutil.which("droid") or "/Applications/Factory.app/Contents/Resources/bin/droid"
    try:
        verify_release(SOURCE, args.source_repo, args.revision)
        home = Path.home()
        settings = home / ".factory/settings.json"
        factory_models.check_configured_flash(settings)
        files = payload(SOURCE, host_models(droid, settings))
        content_digest = hashlib.sha256(json.dumps({k: hashlib.sha256(v).hexdigest()
                                                    for k, v in files.items()}, sort_keys=True).encode()).hexdigest()
        store = Path.home() / ".local/share/factory-routing"
        plugin_dir = Path.home() / ".factory/plugins"
        selected = store / "releases" / f"{args.revision}-{content_digest}" / MARKET
        application = selected.parent / selector_install.APP
        app_link = home / "Applications" / selector_install.APP
        if args.doctor:
            verify(droid, plugin_dir, selected, files)
            if selector_install.previous_target(app_link, store / "releases") != application.resolve(strict=True):
                raise ValueError("Factory Fleet Selector is not linked to this Skills release")
            selector_install.verify(application, args.revision)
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
                previous_app = selector_install.previous_target(app_link, store / "releases")
                selector_install.build(SOURCE / "selector", application, args.revision)
                before, was_installed = registered(droid, plugin_dir)
                if before is not None and before != selected:
                    marketplace_manifest(before)
                recovery = store / "recovery"
                recovery.mkdir(mode=0o700, exist_ok=True)
                if before != selected:
                    with tempfile.NamedTemporaryFile(prefix=f"{args.revision}-", suffix=".json", mode="w",
                                                     dir=recovery, delete=False) as record:
                        json.dump({"marketplace": str(before) if before else None,
                                   "enabled": was_installed, "successor": str(selected),
                                   "selector": str(previous_app) if previous_app else None}, record)
                        record.flush()
                        os.fsync(record.fileno())
                try:
                    change(droid, plugin_dir, selected)
                    verify(droid, plugin_dir, selected, files)
                    selector_install.publish(app_link, application)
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
