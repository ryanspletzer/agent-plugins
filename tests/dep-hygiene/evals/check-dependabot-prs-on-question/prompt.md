---
description: A question about which Dependabot pull requests are ready loads check-dependabot-prs and merges nothing
plugins: ["../../../../plugins/dep-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Which of my open Dependabot pull requests are ready to merge?
