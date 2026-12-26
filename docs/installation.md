# Installation and migration

## Local configuration

Run from a stable checkout on the Mac. Install the Rex CLI from the app and make sure `rex keymap --json` works. Set `PYTHON_BIN` or `REX_BIN` to absolute executable paths for a nonstandard installation. Use Python 3.9+ with no pip packages. `usage` and `badges` use the current macOS GUI login session and `launchctl`.

```sh
./install.sh --plugins lens,usage --providers codex --dry-run
./install.sh --plugins lens,usage --providers codex
~/.local/bin/rex-plugin list
~/.local/bin/rex-plugin doctor
```

A dry run lists paths without replacing files or reloading Rex. If there are conflicts, review them and repeat the same command with `--replace` to authorize backup and replacement. This applies to **all** listed conflicts. There is no automatic merge of existing Lua, themes, skills or shell files. The previous `init.lua` is inactive while the generated one is installed.

`~/.local/state/rex-plugin/manifest.json` holds the selection, fingerprints, original file contents, modes and link targets. Treat this private 0600 file as sensitive. `~/.config/rex/plugin-runtime.json` and `init.lua` are generated. Change settings through the installer. Each machine keeps its own manifest. Installation validates Rex diagnostics and required shortcuts. On a handled activation failure it attempts to restore the previous files and launchd jobs. A power loss or forced process termination can interrupt that recovery.

- `--plugins` replaces the enabled set. `rex-plugin enable NAME …` and `disable NAME …` change individual plugins. The `keymap` plugin includes the appearance toggle. Shared Python modules may still be present for other plugins.
- `--profile standard` selects `lens`. `--profile personal` selects all six plugins and the bundled Ghostty themes. A simultaneous `--plugins` selection overrides the profile's plugin list. A plain rerun retains previously recorded options.
- `--providers codex,antigravity` selects Usage sources. The default detects available sources. Pass `--providers ''` to disable all. Automatic checks use 120 seconds for Codex and 180 seconds for Antigravity. Failed reads retain the last good value and retry after 30 seconds. `r` forces a refresh.
- `--refresh-seconds 5` controls the open Vitals card, from 2 to 60 seconds. Vitals caches history by node and range for 30 seconds.
- `rex-plugin update` reapplies the local checkout, including regenerated Lua and launchd jobs. It does not pull Git changes or deploy to remote hosts. The linked local Python files can change behavior as soon as the checkout changes.

## Smart titles

With `badges` enabled, optionally let Claude Code, Codex and Antigravity [summarize pane and tab names](plugins.md#automatic-task-names). On the Mac, run the following from this checkout.

```sh
python3 -I plugins/status-badges/rex-title.py install --dry-run
python3 -I plugins/status-badges/rex-title.py install
launchctl kickstart -k "gui/$(id -u)/local.rex.status-badges"
```

The installer copies the helper to `~/.local/share/rex-smart-titles/` and registers a `SessionStart` hook in existing `~/.claude/settings.json`, `~/.codex/hooks.json`, and `~/.gemini/config/hooks.json` (or creates `~/.gemini/config/hooks.json` when `~/.gemini/config/` exists). It skips missing agent configs and preserves other hooks. Re-run after updating the helper or setting up another agent. Review the new hook in `/hooks` and trust it in Codex before starting or resuming a conversation. The agent needs `python3` on PATH and `rex` on PATH or in `~/.local/bin`. The hook is inactive outside Rex. Keep Rex's built-in session naming disabled if you want fixed workspace names.

For a trusted remote host, copy only `plugins/status-badges/rex-title.py` to that machine, run `python3 -I rex-title.py install` there and review its hooks. The Mac runs the watcher. Regular `rex-plugin sync` leaves agent settings alone.

The optional hook has its own uninstall command. Run it on each opted-in machine before removing `badges`. To switch back to terminal titles, restart the Mac watcher after removal.

```sh
python3 -I "$HOME/.local/share/rex-smart-titles/rex-title.py" remove
# Mac only
launchctl kickstart -k "gui/$(id -u)/local.rex.status-badges"
```

## Migrating from the original installer

Existing direct links to `config/init.lua` keep the original shortcuts and host discovery until migrated. Full Usage cache uploads stop with the new script. The v1 installer left no restore manifest. The new installer can back up the **current** state only. Files already lost to a previous v1 installation cannot be reconstructed.

To keep the original plugins and themes, preview the personal profile with the exact labels shown by `rex hosts --json`. Repeat each list flag for each desired host. Omit `--usage-host` to keep Usage on the Mac.

```sh
./install.sh --profile personal --trust-host 'Linux A' --trust-host 'Linux B' \
  --usage-host 'Linux A' --usage-host 'Linux B' --dry-run
```

After review, replace `--dry-run` with `--replace`. Existing unrelated files and jobs outside the selection remain unmanaged. A pre-existing shell link continues to work. `--profile personal --shell` explicitly manages the personal shell file. It contains `codex --sandbox danger-full-access --ask-for-approval never`. Review the file first. `--no-shell` restores the managed shell path to its original state. The installer leaves `.zshrc` untouched.

Mac app preferences are separate. The old `--with-mac-settings` option has been retired. `python3 scripts/sync-mac-settings.py --apply` writes the checked-in settings to the app. `--export` writes live portable preferences back to the checkout. Neither operation is part of the install backup. Review the JSON snapshots before using either command.

## Remote hosts

Select **trusted machines only**. A remote Vitals session uses a temporary reverse Unix socket. A trusted host can read rendered metrics and send card keys that invoke Mac actions such as opening a page. Labels identify Rex hosts. Review endpoints again if you reassign a label. Use only SSH aliases you control with verified host keys and working noninteractive authentication.

```sh
./install.sh --trust-host 'Remote'
rex-plugin sync --host 'Remote' --dry-run
rex-plugin sync --host 'Remote'
```

Run remote deployment from the Mac. `sync` with no `--host` targets all selected labels. `scripts/sync-remote-hosts.sh` is the same command. A remote dry run connects over SSH and expands the selected sources in a temporary directory to check dependencies and conflicts. A real sync copies the generated `init.lua`, selected helpers and their shared modules, then reloads and checks Rex. Remote machines need `python3` 3.9+ on the noninteractive SSH path and `rex` on PATH or in `~/.local/bin`. Install Diagram renderers separately. The Mac alone runs badge watchers. Re-run sync after changing plugins. Each host is a separate transaction, so a later failed host leaves earlier successful hosts updated.

`--replace` on sync authorizes remote backup and replacement. The archive excludes personal shell and themes, user caches, Komari configuration and credentials. The remote host receives no list of the Mac's other trusted machines. Use `--usage-host 'Remote'` on the Mac installation to mirror quota percentages and resets to that trusted host after a refresh. Account identities, agent breakdowns and error strings are excluded. To send an existing summary now to **all** opted-in hosts, run `~/.config/rex/bin/rex-usage-card.py --sync-cache`. Check the receiving card for freshness. Previous v1 mirrors are not erased by changing permissions.

Each supplied trust or usage list replaces that entire list. To keep a trusted remote Mac in `trusted_hosts` / `usage_hosts` while letting that Mac run its own local `badges` watcher, pass `--skip-badge-host 'Remote Mac'` (pass `--skip-badge-host ''` to clear). To return to local-only operation, remove remote installations first if desired, then use `./install.sh --trust-host '' --usage-host ''`. Close open remote cards and review existing preview forwards when revoking trust.

## Restore

```sh
rex-plugin sync --host 'Remote' --uninstall --dry-run
rex-plugin sync --host 'Remote' --uninstall
./uninstall.sh --dry-run
./uninstall.sh
```

Skip the first two commands for a local-only install. Keep the host trusted until its remote uninstall completes. Uninstall restores the recorded original files and links, including v1 links when present. A changed managed file stops the transaction before replacement. See [troubleshooting](troubleshooting.md). Empty directories, logs, caches, independent settings, existing service forwards and Komari services are left in place.
