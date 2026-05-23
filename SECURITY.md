# Security

ContextVault is local-first, but it stores sensitive data by design.

The runtime directory can include:

- raw Claude transcripts
- raw Codex rollout JSONL files
- recent user and assistant messages
- project paths
- git status output

Do not publish a runtime directory such as `~/ContextVault`.

Only publish this source repository. The `.gitignore` excludes common runtime
paths, but users should still review `git status` before pushing.

To report a security issue, open a private advisory or contact the repository
owner directly.
