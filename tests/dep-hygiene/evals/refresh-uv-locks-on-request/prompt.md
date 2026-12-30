---
description: A request to refresh stale uv lockfiles loads refresh-uv-locks
plugins: ["../../../../plugins/dep-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Refresh the stale uv lockfiles across my repos.
