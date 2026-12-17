# Developing a plugin

Start with [installation and migration](installation.md). Keep a test HOME and Rex server separate from a working session. A checkout linked to a live installation changes the next helper process immediately.

## Where to change behavior

| Concern | Entry point | Boundary |
| --- | --- | --- |
| Plugin names, shortcuts, installation | `scripts/rex_plugin.py` | `PLUGINS`, `plan()`, `bindings()` and the remote source list in `sync()` |
| Ownership and recovery | `scripts/managed.py` | Compare the manifest before writing, then reload and verify Rex |
| Settings, executable lookup and private writes | `plugins/tools/rex_core.py` | Validate trust, use exact SSH labels, replace JSON atomically |
| Native actions | `config/init.lua` | Gate with `enabled()`, call `check_origin()` before any remote action and use the focused block for popup ownership |
| Shared card loop | `plugins/tools/card.py` | Workers enqueue results. Only the main loop mutates selections and draws frames |
| Source queries and actions | `plugins/tools/host.py` | Query the source host, keep Mac actions and owned forwards separate |
| Domain logic | `lens.py`, `vitals.py` in `plugins/tools/` | Keep data collection separate from rendering and selection |
| Usage and Diagram | `plugins/usage-card/`, `plugins/diagram/` | Standalone CLI entry points support Mac links and remote copies |
| Background events | `plugins/status-badges/`, `launchagents/` | The supervisor handles host discovery and shared seen receipts |

## Add a native action

1. Choose an unused key with `rex keymap --json`. Add a plugin name and action-to-key mapping in `PLUGINS`. New entries join `personal` automatically. Keep the default selection small.
2. Register the matching action and binding inside `if enabled('name') then … end` in `config/init.lua`. Follow Lens for a picker or `bind_card()` for a toggle. A separate client mode can outlive a terminal layer. Keep normal keys inside the card.
3. Put optional code in its own plugin directory. Add the enabled plugin's source files to `plan()` and, if it supports remote execution, the archive in `sync()`. Register shared dependencies in `tool_modules()`. Preserve the relative imports in both layouts. Keep configuration, secrets and session output out of the archive.
4. For remote I/O use a worker. Keep a copy of the selected target with the request, discard stale results and prevent duplicate actions. A new display style must pass the ANSI allowlist in `card.frame()`.
5. Add an isolated test of enabling and disabling the shortcut, a failure path and a restoration check. Document required binaries and what leaves the Mac in both READMEs.

For a Usage source, add discovery and a fetch function in `rex_usage_providers.py`, register the source name and TTL, and add the name to the installer choices. `available_tasks()` must not execute a provider. The fetch function returns a dictionary with `ok` and quota windows or a short error. Add the rows in `quota_groups()` and test the cache with one provider missing. Remote summary fields require a separate allowlist and a privacy test.

## Verification

```sh
python3 -m unittest discover -s tests
luajit tests/task-names.lua
python3 tests/rex-smart-titles.py  # disposable Rex server and synthetic agent
shellcheck install.sh uninstall.sh scripts/sync-remote-hosts.sh
bash -n install.sh && bash -n uninstall.sh && bash -n scripts/sync-remote-hosts.sh
zsh -n config/shell.zsh
git diff --check
python3 scripts/bench-lens.py --repeat 5
python3 scripts/bench-vitals.py
```

The Python suite uses temporary directories and simulated SSH and launchctl. The optional rendering test requires D2 and librsvg. LuaJIT runs simulated watcher events and checks manual naming, reconnects, coalescing and cleanup. `rex do --all tests/task-names.lua` is also supported from the repository root.

Lens creates a disposable Rex server with synthetic colored output and a titled OSC 8 link. It checks the actual destination on every iteration. Its median includes the Python process and Rex query, excluding the native picker. Vitals runs a fresh PTY and a synthetic four-node cache without credentials. Its timing ends when the fourth node appears, before any live reading. Compare runs on the same machine under similar load.
