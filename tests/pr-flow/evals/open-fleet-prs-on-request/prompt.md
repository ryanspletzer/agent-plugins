---
description: An explicit request to roll a change out as pull requests loads open-fleet-prs
plugins: ["../../../../plugins/pr-flow"]
runs: 5
max_turns: 6
allowed_tools: [Read, Glob, Grep, Skill]
---

Run `make fmt` in every one of my repos and open a pull request in each repo it changes, on the branch chore/format.
