# YAML

- Indent with two spaces; never tabs.
- Must pass yamllint with the repo's `.yamllint`.
  The house config extends `relaxed` and disables `line-length`:
  it checks validity (syntax, duplicate keys), not style.
- Quote strings that YAML would otherwise retype: `"on"`, `"yes"`, `"no"`, version numbers like `"3.10"`.
- GitHub Actions workflows must also pass actionlint and zizmor.
  The hardening rules zizmor audits are in the house rules (the `house-rules` skill),
  and its config and command are in `references/ci-and-releases.md` of the `repo-baseline` skill.
- A YAML or JSON file the repo defines a JSON Schema for is validated against it with check-jsonschema:
  `check-jsonschema --schemafile <schema> <files>`.
  Write the schema when other tooling reads the file and a wrong key would otherwise fail late.
- Ansible content must pass `ansible-lint`.
