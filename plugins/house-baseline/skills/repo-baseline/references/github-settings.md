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
gh api -X PUT "repos/OWNER/REPO/actions/permissions/workflow" \
  -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
```

## Labels

Keep GitHub's default labels.
Add only `dependencies` and one label per Dependabot ecosystem (for example `github_actions`).
Do not invent a wider taxonomy until a repo has enough issues to need one.
