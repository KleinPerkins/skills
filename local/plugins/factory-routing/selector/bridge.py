"""Use the active Factory registration, even after a plugin upgrade."""

import json
from pathlib import Path
import sys


def adapter(plugin_dir):
    records = []
    for path in (plugin_dir / "installed_plugins").glob("model-routing-factory-routing-user-*.json"):
        row = json.loads(path.read_bytes())
        if row.get("pluginId") == "model-routing@factory-routing":
            records.append(row["entry"])
    if len(records) != 1 or records[0].get("scope") != "user":
        raise ValueError("Factory needs one user registration for model-routing.")
    cache = (plugin_dir / "cache").resolve(strict=True)
    path = Path(records[0]["installPath"]).resolve(strict=True)
    if not path.is_relative_to(cache):
        raise ValueError("The routing plugin is outside the Factory cache.")
    command = path / "product_route.py"
    if command.is_symlink() or not command.is_file():
        raise ValueError("Install the released Factory routing plugin first.")
    return command


if __name__ == "__main__":
    import os

    try:
        route = adapter(Path.home() / ".factory/plugins")
        os.execv(sys.executable, [sys.executable, "-I", "-B", str(route), *sys.argv[1:]])
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"Factory Fleet Selector: {error}")
