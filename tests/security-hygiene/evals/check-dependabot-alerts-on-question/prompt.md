---
description: A question about vulnerable dependencies across the repos loads check-dependabot-alerts
plugins: ["../../../../plugins/security-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Do any of my repos have open Dependabot alerts for vulnerable dependencies?
