# GitHub settings

## Naming and metadata

- Repo names are lower-case kebab-case.
- The default branch is `main`.
- Every public repo has a description and at least one topic.
- New repos start private and go public deliberately.

## Repo settings (both tiers)

The values are in `assets/repo-settings.json`.

- Merge commits only: squash and rebase merging are off.
- Head branches are deleted on merge.
- Auto-merge is off.
  With zero required approvals, the explicit merge is the only human decision point;
  auto-merge would replace it with whatever is on the branch when the required check goes green.
  A queued Dependabot pull request would also skip the three-day cool-down
  that `merge-dependabot-prs` enforces at merge time.
  CI here runs in about a minute, so waiting costs little.
  Revisit per repo, as a recorded exception, if its required checks grow past roughly ten minutes.
- Issues are on; wiki, projects, and discussions are off.
- Web commit sign-off is not required.

Apply with:

```bash
gh api -X PATCH "repos/OWNER/REPO" --input assets/repo-settings.json
```

## Pull request access (closed and issues-only repos)

The contribution classes are defined in `standard-files.md`.
Closed and issues-only repos restrict pull request creation to collaborators.
Set it with `apply_repo_baseline.py --pull-requests collaborators-only`
(the `pull_request_creation_policy` field in the REST API).
It is never changed unless that option is passed.
Never disable pull requests outright; Ryan's own changes go through them.
There is no matching setting for issues,
which is why closed repos carry the auto-close workflow.

## Commit comments (closed repos)

Closed repos turn off comments on individual commits,
the one remaining place an outside account could post once issues and pull requests are closed to it.
Issues-only and open repos leave them on.

- The setting is **Settings > General > Commits > Allow comments on individual commits**; uncheck it.
- GitHub exposes it through neither the REST nor the GraphQL API (as of 2026-12-22),
  so it is a manual step, and neither the checker nor the apply script covers it.
  Move it into `apply_repo_baseline.py` once an API field exists.
- Leave the account-level default (**Settings > Repositories > Commit comments**) on "Enabled by default":
  it would also switch off comments in open and issues-only repos that have no explicit choice.
- Existing commit comments stay visible; only new ones are blocked.

## Ruleset (gated tier)

One ruleset named `protect-main`, defined in `assets/protect-main.ruleset.json`.

- Targets the default branch, with no bypass actors (the rules bind Ryan too).
- Blocks branch deletion and force pushes.
- Requires signed commits.
- Requires a pull request with zero approvals and merge commits as the only merge method.
- Requires status checks, without requiring the branch to be up to date.

The template requires a single check named `CI Summary`;
replace the list with the repo's real check names when the repo has no aggregate job
(see `ci-and-releases.md`).
To change the checks an existing `protect-main` requires,
run `apply_repo_baseline.py --replace-checks --check NAME` (repeatable);
it sets the list to exactly those names and leaves every other rule as it is.
Add or rename the job on `main` first: a required check that no workflow reports blocks every merge.
Use rulesets, never classic branch protection.
Private repos are carved out while the account is on GitHub Free:
the API answers 403 for rulesets there, so the repo keeps the rest of the gated tier without one.
Add `protect-main` as soon as the repo goes public or the plan changes.
Fold any older second ruleset (for example one named `main`) into `protect-main`
with `apply_repo_baseline.py --fold-ruleset NAME`.
It adds the rule types `protect-main` lacks, then deletes the other ruleset,
and plans nothing when that could loosen protection:
the other ruleset covers more than the default branch,
or both carry a rule type with different parameters.

Create with:

```bash
gh api -X POST "repos/OWNER/REPO/rulesets" --input assets/protect-main.ruleset.json
```

Repo-specific additions are fine on top of the baseline,
such as CodeQL code scanning or Copilot review rules.

## Release protection (gated tier)

Two settings keep a published version from being changed afterwards.
Both cost nothing in a repo that never tags or releases, so every gated repo gets them.

A second ruleset named `protect-release-tags`, defined in `assets/protect-release-tags.ruleset.json`:

- Targets tags matching `v*`, with no bypass actors.
- Blocks deleting a tag and moving it to another commit.
- Leaves tag creation open, so `git push origin vX.Y.Z` works as before.
- It is what protects a repo that tags without a GitHub Release, such as one that publishes a container image.
- The private-repo carve-out above applies to it as well.

Immutable releases are on:

- Once a release is published, its assets cannot be added, replaced, or removed,
  and its tag cannot be moved or deleted while the release exists.
- GitHub generates a release attestation; `gh release verify TAG` checks it.
- It covers only releases published after it was turned on.
- A user account has no account-wide switch, so it is set in each repo.

The apply script creates the ruleset and turns immutable releases on.
It never changes an existing `protect-release-tags`; it notes the difference for a manual fix.

```bash
gh api -X POST "repos/OWNER/REPO/rulesets" --input assets/protect-release-tags.ruleset.json
gh api -X PUT "repos/OWNER/REPO/immutable-releases"
```

What this means for publishing and for withdrawing a release is in `ci-and-releases.md`.

## Security features

Public repos, with values in `assets/repo-security-public.json`:

- Secret scanning and push protection are on.
- Dependabot alerts and Dependabot security updates are on.
- Private vulnerability reporting is on.
- CodeQL code scanning is on where GitHub detects a language it can analyze, other than `actions`
  (zizmor already covers workflows).
  Use default setup, which needs no workflow file and follows the repo's languages as they change.
  A repo that needs a custom build or query suite carries a workflow using `github/codeql-action` instead;
  the checker accepts either.
- AI Scan is off, with values in `assets/repo-ai-scan.json`:
  AI Scan for pull requests, AI Scan for repositories, and its weekly schedule.
  All three consume AI credits, billed to the account even on a public repo,
  and GitHub publishes no cost per scan (as of 2026-12-30).
  A repo that turns one on records it as an exception, naming the switch as the checker prints it
  (for example `pr_scan`).
  Set a budget that stops usage at its limit first, under **Billing > Budgets and alerts** on the account.

Private repos, both tiers:

- Dependabot alerts and Dependabot security updates are on.
  Turning alerts on also turns on the dependency graph, which public repos always have.
- The checker reads both, and `apply_repo_baseline.py` turns them on, alerts first.
- Secret scanning, private vulnerability reporting, CodeQL, and AI Scan stay public-only:
  GitHub Free does not offer them on private repos.

Gated repos, public or private:

- The default `GITHUB_TOKEN` permission is read-only.
- Actions cannot create or approve pull requests.
- Secrets live in repo or environment secrets, never in the tree.
  CI scans the git history for them with betterleaks; see `ci-and-releases.md`.
  GitHub's own secret scanning matches known provider formats only and is not offered on private repos here,
  so it does not replace that job.

```bash
gh api -X PATCH "repos/OWNER/REPO" --input assets/repo-security-public.json
gh api -X PUT "repos/OWNER/REPO/vulnerability-alerts"
gh api -X PUT "repos/OWNER/REPO/private-vulnerability-reporting"
gh api -X PATCH "repos/OWNER/REPO/code-scanning/default-setup" -f state=configured
gh api -X PATCH "repos/OWNER/REPO/code-scanning/ai-scan" --input assets/repo-ai-scan.json
gh api -X PUT "repos/OWNER/REPO/actions/permissions/workflow" \
  -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
```

## Settings no script covers

GitHub exposes none of these through the REST or GraphQL API (as of 2026-12-30),
so neither script reads or sets them, and the checker names them on its last line.
Move each into the scripts once an API field exists.
Commit comments, above, is the other one.

Per repo, under **Settings > Advanced Security**:

- **Grouped security updates** is on, so one pull request carries every security fix for an ecosystem.
  The `groups` block in `assets/dependabot.yml` has no `applies-to`,
  so it groups version updates only and does not replace this setting.
- **Malware alerts** is on in every repo; it needs Dependabot alerts on first.
  It covers Composer, Go, Maven, npm, NuGet, pip, RubyGems, and Rust packages on the default branch,
  and costs nothing where a repo has none of them.
  It skips GitHub Actions pinned to a commit SHA, which is every action here.
  `GET /repos/OWNER/REPO/dependabot/alerts?classification=malware` lists a repo's malware alerts,
  but answers an empty list whether the setting is on or off, so it cannot stand in for a check.
- **Automatic dependency submission** is off.
  It runs an Actions job to resolve dependencies for ecosystems without a lockfile;
  repos here commit lockfiles, which the dependency graph already reads.
- **Dependabot auto-triage rules** stay off unless alert noise in a repo calls for the preset.
- **Dependabot version updates** come from the repo's `.github/dependabot.yml`
  (see `ci-and-releases.md`), never from the **Create dependabot.yml** button.
- **Runner type** stays on the standard GitHub runner.
- **Copilot Autofix** is on in public repos.
  It suggests fixes on CodeQL alerts, needs CodeQL set up, and consumes no AI credits.
- **Agentic autofix** is off.
  It assigns a code scanning alert to Copilot, which opens a fix pull request, and consumes AI credits.
  `POST /repos/OWNER/REPO/code-scanning/agentic-autofixes` starts a fix, but no endpoint reads or sets the switch.
- **Scan for AI applications** is off.
  It comments on pull requests about risks in AI applications and agents, such as indirect prompt injection,
  and consumes AI credits.
  Turn it on, as a recorded exception, only in a repo that builds one.

Account-wide, under **Settings > Code security** on the account (set 2026-12-30):

- **Automatically enable for new repositories** is checked for the dependency graph, Dependabot alerts,
  Dependabot security updates, and grouped security updates,
  so a new private repo is covered before the apply script first runs on it.
- **Automatically enable for new public repositories** is checked for private vulnerability reporting.
  The apply script still sets it on a repo that goes public later, which that checkbox does not reach.
- It is unchecked for Dependabot on self-hosted runners.
- Those checkboxes cover new repos only.
  For existing repos, the apply script turns on alerts and security updates;
  grouped security updates need **Enable all** on that page, or the per-repo switch.
- Malware alerts has no row on that page, so it has neither a default for new repos nor an **Enable all**.
  Turn it on in each repo, new ones included.

## Labels

Keep GitHub's default labels.
Add only `dependencies` and one label per Dependabot ecosystem (for example `github_actions`).
Do not invent a wider taxonomy until a repo has enough issues to need one.
