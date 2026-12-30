# Generative testing

Property-based testing and fuzzing, in any language.
They add to a repo's example tests and never replace them.

## When

- Code that parses, validates, normalizes, or rewrites text or data gets property tests beside its example tests.
- A property states what holds for every input,
  with the expected answer known from how the input was built, never computed by the code under test.
- Where no such surface exists (glue scripts, configuration, documentation), add nothing.
- When a property fails against real code, fix the code;
  narrow the generator only when the input it produced cannot occur.

## Which tool

| Surface | Tool |
| ------- | ---- |
| Python | [Hypothesis](https://hypothesis.readthedocs.io) |
| Rust, Go, OCaml, and any other language with a released Hegel library | [Hegel](https://hegel.dev) |
| TypeScript and JavaScript | Hegel once its library is released; fast-check until then |
| A stateful web UI or terminal UI | [Bombadil](https://github.com/antithesishq/bombadil) |
| Python that parses untrusted bytes: a hand-written binary or protocol parser, or code over a C extension | [Atheris](https://github.com/google/atheris), as well as Hypothesis |

Suggest the tool when work creates or touches a surface in this table, without waiting to be asked.
C#, PowerShell, and shell have no generative-testing rule.

## Rules

- Check the tool before adopting it: that it has a release for the language,
  and that it supports the project's interpreter or compiler version.
  Hegel's language list is still growing, and Atheris can lag behind new Python versions.
- The tool is a development dependency, installed under the cool-down like any other.
- Python property tests go in `test_<subject>_properties.py`, beside the example tests,
  and run in the repo's one test command.
- A Bombadil specification lives in the repo and runs in CI against the app started locally.
- A fuzzer runs for as long as it is given, so it stays out of the default test command and out of `make check`.
  Run it from its own manual or scheduled workflow, with a time limit.
- Every input a fuzzer or a property finds becomes an example test, so the failure stays covered
  when the generator changes.
