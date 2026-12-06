"""Build and publish the user-level menu bar app alongside the plugin."""

import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile


APP = "Factory Fleet Selector.app"
BUNDLE_ID = "com.kleinperkins.factory-fleet-selector"


def build(source, app, revision):
    if app.exists():
        verify(app, revision)
        return
    with tempfile.TemporaryDirectory(dir=app.parent) as work:
        bundle = Path(work) / APP
        contents = bundle / "Contents"
        resources = contents / "Resources"
        binary = contents / "MacOS/FleetSelector"
        binary.parent.mkdir(parents=True)
        resources.mkdir()
        shutil.copyfile(source / "bridge.py", resources / "bridge.py")
        with (contents / "Info.plist").open("wb") as stream:
            plistlib.dump(dict(CFBundleIdentifier=BUNDLE_ID, CFBundleExecutable=binary.name,
                               CFBundleName="Factory Fleet Selector", CFBundlePackageType="APPL",
                               CFBundleVersion="1", LSUIElement=True, LSMinimumSystemVersion="13.0",
                               FleetPython=sys.executable, FleetSkillsRevision=revision), stream)
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-swift-version", "5", "-parse-as-library",
                        "-target", platform.machine() + "-apple-macosx13.0",
                        "-module-cache-path", str(Path(work) / "modules"),
                        "-O", str(source / "FleetSelector.swift"), "-o", str(binary)],
                       check=True, timeout=180)
        subprocess.run(["/usr/bin/codesign", "--sign", "-", str(bundle)], check=True, timeout=30)
        verify(bundle, revision)
        bundle.rename(app)


def verify(app, revision):
    with (app / "Contents/Info.plist").open("rb") as stream:
        receipt = plistlib.load(stream)
    if receipt.get("CFBundleIdentifier") != BUNDLE_ID or receipt.get("FleetSkillsRevision") != revision:
        raise ValueError("Fleet Selector differs from the selected Skills revision")
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True, timeout=30)


def previous_target(link, releases):
    if not link.is_symlink():
        if link.exists():
            raise ValueError("Move the existing Factory Fleet Selector app before installing the managed copy")
        return None
    target = link.resolve()
    if not target.is_relative_to(releases.resolve()) or target.name != APP:
        raise ValueError("The existing Fleet Selector link is outside the managed release directory")
    return target


def publish(link, app):
    app = app.resolve(strict=True)
    if link.is_symlink() and link.resolve() == app:
        return
    link.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=link.parent) as work:
        pending = Path(work) / APP
        pending.symlink_to(app)
        os.replace(pending, link)
