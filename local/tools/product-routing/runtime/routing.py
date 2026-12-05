#!/usr/bin/env python3
"""Inspect the catalog, change a scoped preference, and record assignment handoffs."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

# Also used from an immutable release with Python isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import load_definitions, read_json, resolve, validate
from store import Store


def state_path():
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not base.is_absolute():
        raise ValueError("XDG_STATE_HOME must be absolute")
    return base / "product-routing" / "assignments.sqlite3"


def open_store(path=None):
    path = Path(path or state_path())
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("routing state needs a private directory owned by this user")
    if path.is_symlink():
        raise ValueError("routing database must be a regular file")
    return Store(path)


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--database", type=Path, help="private state file (defaults to XDG state)")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("defaults", help="print the reviewed portable catalog")
    for name in ("list", "show"):
        inspect = commands.add_parser(name, help="browse versioned definitions")
        inspect.add_argument("category", choices=("roles", "deployments", "harnesses", "environments", "profiles", "fleets", "routers"))
        if name == "show":
            inspect.add_argument("reference")
        choice = inspect.add_mutually_exclusive_group()
        choice.add_argument("--catalog", type=Path)
        choice.add_argument("--scope", help="browse the admitted snapshot for this scope")
    check = commands.add_parser("validate", help="check a catalog without activating it")
    check.add_argument("catalog", type=Path)
    select = commands.add_parser("select", help="atomically set a fleet, router, or both")
    select.add_argument("scope")
    select.add_argument("--catalog", type=Path, help="defaults to the last admitted catalog for this scope")
    select.add_argument("--fleet")
    select.add_argument("--router")
    select.add_argument("--expected-revision", type=int)
    for name in ("selection", "catalog", "active"):
        commands.add_parser(name).add_argument("scope")
    start = commands.add_parser("begin")
    start.add_argument("scope")
    start.add_argument("task", type=Path, help="typed task assessment JSON")
    start.add_argument("--assignment", help="stable idempotency key for this assignment")
    commands.add_parser("inspect").add_argument("assignment")
    for name in ("retry", "finish", "abandon", "handoff"):
        event = commands.add_parser(name)
        event.add_argument("assignment")
        event.add_argument("attempt", type=int, help="observed attempt generation")
        if name == "handoff":
            event.add_argument("task", type=Path)
    return cli


def execute(args):
    if args.command in ("list", "show"):
        if args.scope:
            catalog = open_store(args.database).active_catalog(args.scope)
            if catalog is None:
                raise ValueError("no active selection for scope")
        elif args.catalog:
            catalog = validate(read_json(args.catalog))
        else:
            catalog = load_definitions(Path(__file__).resolve().parent.parent / "definitions")
        if args.command == "list":
            return sorted(catalog[args.category])
        if args.category == "profiles":
            return resolve(catalog, args.reference)
        return catalog[args.category][args.reference]
    if args.command == "defaults":
        return load_definitions(Path(__file__).resolve().parent.parent / "definitions")
    if args.command == "validate":
        catalog = validate(read_json(args.catalog))
        return {"valid": True, "fleets": sorted(catalog["fleets"]), "routers": sorted(catalog["routers"])}
    store = open_store(args.database)
    if args.command == "select":
        if ":" in args.scope:
            raise ValueError("use the owning adapter to select a namespaced scope and validate native bindings")
        catalog = read_json(args.catalog) if args.catalog else store.active_catalog(args.scope)
        return store.select(args.scope, catalog, fleet=args.fleet, router=args.router,
                            expected_revision=args.expected_revision)
    if args.command == "active":
        return store.active(args.scope)
    if args.command == "selection":
        return store.selection(args.scope)
    if args.command == "catalog":
        return store.active_catalog(args.scope)
    if args.command == "inspect":
        return store.inspect(args.assignment)
    if args.command == "begin":
        return store.begin(args.scope, store.active_catalog(args.scope), read_json(args.task),
                           assignment=args.assignment)
    if args.command == "handoff":
        scope = store.inspect(args.assignment)["selection"]["scope"]
        return store.handoff(args.assignment, args.attempt, store.active_catalog(scope), read_json(args.task))
    return getattr(store, args.command)(args.assignment, args.attempt)


def main():
    cli = parser()
    try:
        result = execute(cli.parse_args())
    except (ValueError, OSError, KeyError, sqlite3.Error) as error:
        cli.exit(1, f"Product routing: {error}\n")
    if isinstance(result, dict) and ("definitions_digest" in result or "request_digest" in result):
        result = {key: value for key, value in result.items() if key not in {"definitions", "candidates"}}
        if "selection" in result:
            result["selection"] = {k: v for k, v in result["selection"].items() if k != "definitions"}
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
