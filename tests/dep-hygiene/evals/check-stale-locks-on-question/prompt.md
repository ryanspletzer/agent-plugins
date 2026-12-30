---
description: A question about stale lockfiles loads check-stale-locks and refreshes nothing
plugins: ["../../../../plugins/dep-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Which of my repos have a stale uv.lock?
