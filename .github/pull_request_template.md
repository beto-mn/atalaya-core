<!--
  ⚠️ PR Title: must follow `<gitmoji> <type>(<scope>): <description> (ATA-<n>)` —
     same convention as commit messages (Conventional Commits + gitmoji).
     The Linear ID links this PR to its issue (also present in the branch name).

     Examples:
       ✨ feat(api): add monthly expenses endpoint (ATA-12)
       🐛 fix(collectors): handle empty feed (ATA-18)

  Merge: "Create a merge commit" (no squash, no rebase), so the branch
  start and end stay visible in master. Only the repo owner merges.

  Delete the sections that don't apply. Keep the structure so reviewers
  can scan the PR in 30 seconds.
-->

## 📋 Summary

<!-- 1–3 bullets: WHAT this PR changes. Keep the "why" for Motivation if it's not obvious from the title. -->

-
-

## 🏷️ Type of change

<!-- Check one. If multiple apply, split into separate PRs. -->

- [ ] ✨ feat — new feature
- [ ] 🐛 fix — bug fix
- [ ] ♻️ refactor — code change that neither fixes a bug nor adds a feature
- [ ] 📝 docs — documentation only
- [ ] ✅ test — adding or correcting tests
- [ ] 🔧 chore — tooling, config, deps
- [ ] ⚡ perf — performance improvement
- [ ] 👷 ci — CI/CD changes only

## 🔗 Linear

- 📌 **Issue**: ATA-<n>
- 🧩 **Parent**: ATA-<n> <!-- if this is a sub-issue -->
- ⛓️ **Depends on**: <!-- producer PRs already merged in other repos, if any -->

## 💡 Motivation

<!-- Optional. Use this when the "why" is not obvious from the title. -->

## 🧪 Test plan

<!-- Commands from this repo's AGENTS.md, run on the final head. Report test counts. Anything not run is "not verified". -->

- [ ] 🧹 Lint + format — no errors
- [ ] 📘 Typecheck — no errors
- [ ] 🧪 Tests — all green (<n> tests)
- [ ] 🔍 Local agent review — APPROVED
- [ ] 👀 Manual verification: <what you called / where you looked>

## 🔌 API contract

<!-- Delete if no endpoint, schema or error changes. Consumers (atalaya-web) rely on this. -->

- **Endpoints added / changed**:
- **New fields serialized outward** (reviewed for exposure):
- **Error responses**:
- **Breaking change**: no / yes — <how consumers are affected>

## 🛡️ Security and data

<!-- Anything left unchecked is a blocker. -->

- [ ] 🔐 No secrets in the diff or branch history
- [ ] 🙈 No finance or knowledge-base data in code, fixtures, logs or this PR
- [ ] 🚪 Every new route verifies authentication and scope

## 👤 Human-only follow-ups

<!-- Actions only the repo owner can do (dashboards, secrets, `terraform apply`). Delete if none. -->

- [ ]

## ⚠️ Deviations

<!-- Differences from the issue's acceptance criteria, with the reason. Write "None" if there are none. -->
