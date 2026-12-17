#!/opt/homebrew/bin/python3
"""Export or apply portable Rex for Mac UI preferences as human-readable JSON.

Rex natively stores GUI preferences in macOS UserDefaults (`com.superlogical.rex`).
This helper syncs ONLY portable look-and-feel settings (typography, sidebar, panes,
window transparency/blur, themes, developer flags) to/from:
  - config/mac-settings.json
  - config/custom-themes.json

Machine-specific / private keys (remote host endpoints, notification history,
read receipts, window frames, updater state) are never exported or overwritten.

Usage:
  ./scripts/sync-mac-settings.py --export   # Live Rex Mac prefs -> repo JSON
  ./scripts/sync-mac-settings.py --apply    # Repo JSON -> live Rex Mac prefs (restart Rex to take full effect)
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path

DOMAIN = "com.superlogical.rex"
REPO_DIR = Path(__file__).resolve().parent.parent
SETTINGS_JSON = REPO_DIR / "config" / "mac-settings.json"
THEMES_JSON = REPO_DIR / "config" / "custom-themes.json"

PORTABLE_KEYS = [
    # Typography & terminal
    "Workspace.terminalFontName",
    "Workspace.terminalFontPointSize",
    "Workspace.terminalFallbackFontNames",
    "Workspace.terminalCellHeightPercent",
    "Workspace.terminalCharacterSpacing",
    "Workspace.terminalFontSmoothing",
    "Workspace.terminalSynthesizesMissingStyles",
    "Workspace.terminalUsesBoldFace",
    "Workspace.terminalUsesItalicFace",
    "Workspace.terminalCursorStyle",
    "Workspace.terminalCopyOnSelect",
    "Workspace.terminalSelectionBackground",
    "Workspace.terminalSelectionForeground",
    "Workspace.terminalUseThemePalette",
    # Sidebar & tabs
    "Workspace.sidebarPosition",
    "Workspace.sidebarWidth",
    "Workspace.sidebarTextPointSize",
    "Workspace.sidebarCollapsed",
    "Workspace.sidebarShowsActivity",
    "Workspace.activityGrouping",
    "Workspace.tabStyle",
    "Workspace.tabBarEdge",
    "Workspace.tabIconCount",
    "Workspace.tabIconTintMode",
    "Workspace.tabsFillAvailableSpace",
    # Panes & highlights
    "Workspace.paneDensity",
    "Workspace.inactivePaneContentOpacity",
    "Workspace.inactivePaneSurfaceOpacity",
    "Workspace.showsActivePaneBorder",
    # Appearance, themes & window effects
    "Workspace.appearance",
    "Workspace.interfaceStyle",
    "Workspace.appIcon",
    "Workspace.lightThemeID",
    "Workspace.darkThemeID",
    "Workspace.lightUsesExtendedThemePalette",
    "Workspace.darkUsesExtendedThemePalette",
    "Workspace.usesAdvancedCustomization",
    "Workspace.usesInactiveWindowStyles",
    "Workspace.windowTransparencyPercent",
    "Workspace.windowBlurPercent",
    "Workspace.launchKeyboardLayoutID",
    # Developer & experiments
    "rex.developer-mode-enabled",
    "rex.agents.names-sessions",
    "Workspace.experiments.isAdvancedAppearanceEnabled",
    "Workspace.experiments.usesNewQuickSwitcher",
]


def read_live_defaults() -> dict:
    raw = subprocess.check_output(["defaults", "export", DOMAIN, "-"], stdin=subprocess.DEVNULL)
    return plistlib.loads(raw)


def export_settings() -> int:
    live = read_live_defaults()
    exported = {k: live[k] for k in PORTABLE_KEYS if k in live}
    SETTINGS_JSON.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_JSON.write_text(json.dumps(exported, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(exported)} settings -> {SETTINGS_JSON}")

    raw_themes = live.get("Workspace.customThemes")
    if isinstance(raw_themes, bytes):
        themes = json.loads(raw_themes.decode("utf-8"))
        THEMES_JSON.write_text(json.dumps(themes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Exported {len(themes)} custom themes -> {THEMES_JSON}")
    return 0


def apply_settings() -> int:
    if not SETTINGS_JSON.exists():
        print(f"Missing {SETTINGS_JSON}", file=sys.stderr)
        return 1

    live = read_live_defaults()
    desired = json.loads(SETTINGS_JSON.read_text(encoding="utf-8"))
    for k in PORTABLE_KEYS:
        if k in desired:
            live[k] = desired[k]

    if THEMES_JSON.exists():
        themes = json.loads(THEMES_JSON.read_text(encoding="utf-8"))
        live["Workspace.customThemes"] = json.dumps(themes, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    payload = plistlib.dumps(live, fmt=plistlib.FMT_BINARY)
    subprocess.run(["defaults", "import", DOMAIN, "-"], input=payload, check=True)
    print("Applied portable Rex Mac settings & custom themes to com.superlogical.rex.")
    print("Tip: Restart Rex.app if any visual preference did not refresh immediately.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Export/apply portable Rex Mac UI settings as JSON")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--export", action="store_true", help="Export live Rex prefs to config/*.json")
    group.add_argument("--apply", action="store_true", help="Apply config/*.json into live Rex prefs")
    args = parser.parse_args()
    return export_settings() if args.export else apply_settings()


if __name__ == "__main__":
    sys.exit(main())
