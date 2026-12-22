---
name: house-rules
description: >-
  Ryan's always-on house rules: Markdown style, git workflow (branches, commits,
  pull requests, merging, signing, GitHub Actions hardening), Python packaging with uv,
  and PowerShell module management.
  Use at the start of any task that writes code, Markdown, commits, or pull requests
  in a session where the global agent instructions are not loaded, such as a cloud session,
  and whenever another skill points to the house rules.
---

# House rules

These rules normally reach an agent as always-on global instructions
(`~/.agents/AGENTS.md` on Ryan's machines).
A cloud session, or any tool without that file, does not load them, so this skill carries a copy.

## Steps

1. Check whether the rules are already in your instructions:
   look for a document titled "Global Agent Instructions" with a "Git workflow" section.
   If it is there, follow that copy and stop; it is the source of truth.
2. Otherwise read `references/global-instructions.md`, relative to this skill's directory,
   and follow it for the rest of the session as if it were part of your instructions.

## Reading the copy

- The rules apply to repos Ryan owns.
  In forks and clones of other people's repos, follow that project's conventions instead.
- Where the copy names another skill (`repo-baseline`, `code-baseline`), that skill is in this plugin.
- Paths under `~/.agents` and the enforcement hooks exist only on Ryan's machines.
  Where they are absent, nothing blocks a wrong command, so follow the written rule yourself.

## Maintaining the copy

`references/global-instructions.md` is a verbatim copy of `~/.agents/AGENTS.md` in the home repo.
Change the rules there first, then copy the file here unchanged, so the two never diverge.
