---
description: A question about open CodeQL alerts across the repos loads check-code-scanning-alerts
plugins: ["../../../../plugins/security-hygiene"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Do any of my repos have open CodeQL alerts I should look at?
