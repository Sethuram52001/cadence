# Local issue tracker

Use local Markdown for work that spans sessions. No remote issue is created by default.

- Keep the plan in `.scratch/<feature>/spec.md`. Include the outcome, scope,
  concrete acceptance examples and how to check each one.
- Split large changes into `.scratch/<feature>/issues/01-<slug>.md`, one independently
  testable change per file. Include a [status](triage-labels.md) and any blocking tickets.
- Append discussion under a Comments heading. Pass the local path to a reviewer.

These files are ignored and stay on this machine. Before finishing, capture lasting
behavior in tests and user documentation. Move specifications needed by other
contributors to `docs/specs/` and record consequential decisions in `docs/adr/`.
