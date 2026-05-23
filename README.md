# ContextVault

ContextVault is a local recovery layer for agent work. It captures compact-safe
handoffs from Claude Code and Codex, keeps short cross-agent inbox notes, and
writes raw transcript or rollout backups when context is likely to be lost.

It is intentionally simple:

- local files only
- no server
- no network calls at runtime
- Python standard library only
- installable with one command

## What It Does

- Claude Code `PreCompact` and `PostCompact` hooks write recovery handoffs.
- Codex `Stop` hook writes a short turn-end handoff.
- A macOS LaunchAgent can run `codex_watchdog.py` to watch Codex token usage and
  write handoffs at 70%, 80%, and 90% of the model context window.
- Codex compaction events produce post-compact handoffs.
- Cross-agent inbox files give Claude, Codex, and other local agents a small
  startup context instead of loading long histories.

## Install

From a cloned repo:

```bash
./install.sh
```

One-line remote install after publishing this repo:

```bash
curl -fsSL https://raw.githubusercontent.com/elninozhong/contextvault/main/install.sh | bash
```

If you publish under another GitHub path, pass the repo URL:

```bash
curl -fsSL https://raw.githubusercontent.com/YOUR_NAME/contextvault/main/install.sh \
  | CONTEXTVAULT_REPO=https://github.com/YOUR_NAME/contextvault.git bash
```

The default runtime directory is:

```text
~/ContextVault
```

Override it with:

```bash
./install.sh --vault "$HOME/.contextvault/runtime"
```

## Install Options

```bash
./install.sh --help
```

Useful flags:

- `--no-claude-hooks`: do not modify `~/.claude/settings.json`
- `--no-codex-hooks`: do not modify `~/.codex/hooks.json`
- `--no-launch-agent`: do not install the Codex watchdog LaunchAgent
- `--no-start-launch-agent`: write the plist but do not start it
- `--thresholds 60,75,90`: change Codex watchdog thresholds
- `--interval 15`: change watchdog polling interval in seconds

## Runtime Layout

The installer creates:

```text
~/ContextVault/
  bin/
  handoffs/
  raw/
    claude/
    codex/
  inbox/
    claude.md
    codex.md
  activity/index.md
  projects/
  state/
  logs/
```

Do not publish the runtime directory. It contains private handoffs and raw
conversation backups. Publish this source repository instead.

## Verify

Run tests from the source repo:

```bash
python3 -m unittest discover -s tests
```

Run the Codex watchdog once:

```bash
CONTEXTVAULT_HOME="$HOME/ContextVault" python3 "$HOME/ContextVault/bin/codex_watchdog.py" once
```

On macOS, check the LaunchAgent:

```bash
launchctl print "gui/$(id -u)/io.github.contextvault.codex-watchdog"
```

## Security Notes

ContextVault stores local transcripts and rollouts. That is the point of the
tool, but it also means the runtime directory can contain sensitive user data.

- Keep `~/ContextVault/raw`, `~/ContextVault/handoffs`, and `~/ContextVault/logs`
  out of Git.
- Review `~/ContextVault/codex-hooks.json` before merging hooks if you want a
  manual approval step.
- The installer preserves unrelated Claude and Codex settings, but it does write
  hook config files.

## Uninstall

```bash
./uninstall.sh
```

The uninstall script removes the LaunchAgent only. It does not delete runtime
data, because handoffs and raw backups may be the only recovery copy.
