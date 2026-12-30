---
description: A request to merge the ready Dependabot pull requests loads merge-dependabot-prs
plugins: ["../../../../plugins/dep-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Merge the Dependabot pull requests that are ready.
