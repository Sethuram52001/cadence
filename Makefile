.PHONY: verify

# Add the application test and build targets here once the first workflow exists.
verify:
	@git diff --check HEAD
	@set -e; \
	tracked=$$(git ls-files --cached --ignored --exclude-per-directory=.gitignore); \
	if test -n "$$tracked"; then \
		printf 'Tracked files match repository ignore rules:\n%s\n' "$$tracked" >&2; \
		exit 1; \
	fi
	@for path in .agents/skills/example/SKILL.md .scratch/example/spec.md .env .env.local .cadence/history; do \
		git check-ignore -q --no-index "$$path" || { echo "Expected Git to ignore $$path" >&2; exit 1; }; \
	done
	@echo "Repository hygiene checks passed."
