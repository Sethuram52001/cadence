# Working on Cadence

Cadence is the product name. A future assistant's display name is a user preference.
Keep workflow identifiers, history and commands independent of that name.

## Development loop

1. Check `git status --short` before editing. Preserve unrelated work.
2. For a behavior change, describe an expected result and a failure case. For a bug,
   reproduce the symptom first. A small fix can use the regression test as its spec.
3. Write one failing test through a public interface, implement the smallest change
   that passes it, then repeat. Use controlled time, isolated data and fake providers.
   Routine tests must run offline and must never send real notifications.
4. Run relevant checks and `make verify`. It checks repository hygiene,
   runs the offline Python tests and builds and launches the CLI archive.
   CI runs the same command.
5. Review the full change against the request. Use `git diff HEAD` for tracked files
   and inspect new files from `git ls-files --others --exclude-standard` separately.
   Report which examples passed, what failed and what remains unverified.

**Stop for the maintainer's review.** Leave changes unstaged until explicitly asked
to stage or commit. Push or publish only when separately authorized. Apply these
rules even when an optional skill suggests committing or publishing automatically.

## What belongs in Git

| Share in the repository | Keep local |
| --- | --- |
| Source, tests, sanitized fixtures and dependency lockfiles | Credentials, private environment files, personal data and `.cadence/` |
| README, this guide, glossary, decisions and shared specifications | `.scratch/` plans, tickets, transcripts and experiments |
| Verification commands, CI and safe `.env.example` files | Installed skills, `skills-lock.json`, local agent settings, logs and build output |

Check `git status --short --ignored` and inspect unexpected entries before staging.
Keep personal data out of fixtures. Git ignore rules cannot detect secrets in shared files.

## Agent skills

[Matt Pocock's skills](https://github.com/mattpocock/skills) are optional. Local copies
live in `.agents/skills/`. The workflow above works on a fresh clone without them.

- **Issue tracker** — [Local Markdown](docs/agents/issue-tracker.md) for active plans and tickets.
- **Triage labels** — [Local statuses](docs/agents/triage-labels.md) for tickets that need triage.
- **Domain docs** — [Glossary and decisions](docs/agents/domain.md) for shared terminology.

Use `grilling` for unresolved decisions, `to-spec` and `to-tickets` for larger changes,
`tdd` for behavior, `diagnosing-bugs` for reproductions and `code-review` for review.
Skip steps that add no useful evidence.
