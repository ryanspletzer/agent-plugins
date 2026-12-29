# Docker

## Dockerfiles

- Must pass hadolint: `hadolint <file>` for every tracked `Dockerfile` and `Dockerfile.*`.
- Silence a rule inline with `# hadolint ignore=DL3008` on the line above the instruction,
  after a comment giving the reason.
  A rule the whole repo opts out of goes in `.hadolint.yaml` with the same comment.
- Pin the base image to a tag and a digest (`FROM image:1.2.3@sha256:...`);
  the tag is documentation and the digest is what Docker pulls.
- Run as a non-root `USER` unless the image must be root, and say why in a comment when it must.
- Use the exec form for `CMD` and `ENTRYPOINT` (`CMD ["app", "--flag"]`), so signals reach the process.
- Copy only what the image needs, and keep a `.dockerignore` beside any `Dockerfile` whose context is the repo root.
- Never put a secret in an `ARG`, an `ENV`, or a copied file; mount it at build time with `--mount=type=secret`.

## Package installs

A package manager inside a `RUN` step resolves fresh, with none of the machine's cool-down settings.
Install from the project's lockfile (`uv sync --locked`, `bun install --frozen-lockfile`),
or apply the gate listed in `cooldown.md`.

## CI

Run hadolint over every tracked Dockerfile.
hadolint publishes no PyPI or npm package of its own, so CI downloads the release binary for a pinned version
and verifies it against the release's `checksums.sha256` before running it.
