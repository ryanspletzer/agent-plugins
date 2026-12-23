# PowerShell Style Skill

An agent skill providing PowerShell best practices and style guidance,
based on the community-driven
[PoshCode/PowerShellPracticeAndStyle](https://github.com/PoshCode/PowerShellPracticeAndStyle)
guide.

## Purpose

This skill helps Claude write clean, maintainable PowerShell code by providing:

- **Naming conventions** - Verb-Noun patterns, parameter naming, case rules
- **Function structure** - Advanced functions, CmdletBinding, validation
- **Error handling** - Try/catch patterns, terminating errors, best practices
- **Output formatting** - Stream selection, pipeline output, object design
- **Documentation** - Comment-based help, parameter docs, commenting rules
- **Performance** - Measurement, readability trade-offs, performance hierarchy
- **Security** - PSCredential, SecureString, credential persistence

## Installation

This plugin ships in the
[`ryanspletzer/agent-plugins`](https://github.com/ryanspletzer/agent-plugins) marketplace.
In Claude Code, after adding the `ryanspletzer` marketplace:

```text
/plugin install powershell-style@ryanspletzer
```

For claude.ai and the other tools, see the [marketplace README](../../README.md#install).

To use the skill without a plugin system,
copy or symlink the skill directory into your skills folder:

```bash
ln -s ~/git/agent-plugins/plugins/powershell-style/skills/powershell-style ~/.claude/skills/powershell-style
```

## Files

| File | Description |
|------|-------------|
| `plugin.json` | Portable Agent Plugins manifest, read by Codex and Copilot CLI |
| `.claude-plugin/plugin.json` | Claude Code plugin manifest |
| `.antigravity-plugin/plugin.json` | Antigravity CLI plugin manifest |
| `.cursor-plugin/plugin.json` | Cursor (Grok Build) plugin manifest |
| `assets/icon.png` | Plugin icon |
| `skills/powershell-style/SKILL.md` | Main skill file with quick reference and core guidance |
| `skills/powershell-style/references/` | Topic guides: naming, functions, error handling, output, documentation, performance, security |
| `LICENSE` | CC BY-SA 4.0 license |

## Complementary Tools

This skill works alongside:

- **PowerShell Editor Services LSP** - Code intelligence, go-to-definition
- **PSScriptAnalyzer** - Static analysis for code issues

The skill provides higher-level design guidance,
while these tools catch syntax-level issues.

## Quick Reference

| Topic | Key Rule |
|-------|----------|
| Function names | `Verb-Noun` with approved verbs |
| Parameters | Full names, PascalCase, explicit types |
| Indentation | 4 spaces (not tabs) |
| Braces | Opening brace on same line (OTBS) |
| Line length | 115 characters max |
| Output | Objects via pipeline, not `Write-Host` |

## Attribution

Based on [PoshCode/PowerShellPracticeAndStyle](https://github.com/PoshCode/PowerShellPracticeAndStyle)
by Don Jones, Matt Penny, Carlos Perez, Joel Bennett, and the PowerShell community.

## License

[Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)](LICENSE)

This license matches the original PoshCode guide,
ensuring derivative works maintain the same open licensing terms.
