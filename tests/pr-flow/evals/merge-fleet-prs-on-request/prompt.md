---
description: An explicit request to merge a rollout's pull requests loads merge-fleet-prs
plugins: ["../../../../plugins/pr-flow"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Merge the chore/add-editorconfig pull requests across all my repos.
