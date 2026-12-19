# Cadence product vision

Cadence is a personal automation engine that helps people save time, maintain
consistency, reduce mental load and continuously grow through configurable
workflows and proactive personal assistance.

It acts independently within explicitly delegated boundaries, while keeping
users in control of their preferences and decisions.

The [product requirements](../specs/product-requirements.md) describe what
users can expect across workflows and which capabilities are in the MVP.

## Who Cadence serves

The maintainer's everyday routines guide development. Other people should be
able to adapt the same engine to their own routines by changing workflow
settings. Personal preferences belong outside the shared code.

## What users can delegate

> Execute within explicitly delegated boundaries. Seek approval before
> expanding or changing those boundaries.

Users choose how much initiative each [workflow](../../CONTEXT.md#language)
can take. The default is proactive assistance. For example, Cadence can
prepare a catch-up exercise after a missed study session and suggest a time
to complete it. Moving the session requires approval unless the user has
already delegated that decision.

A standing instruction to email a daily brief authorizes each scheduled
delivery. Adding a recipient outside that instruction requires approval.

## Initial scope

Cadence will start with a macOS CLI and one workflow template, Technology
Brief. Users can configure several independent workflows from it in code.
Composing workflows from individual steps and writing custom
workflows in code are future possibilities. An optional assistant's display
name stays independent of workflow identifiers, commands and history.

Cadence should use deterministic behavior wherever practical and remain
usable without AI. Individual workflows may require AI. For example, a
future scheduled reminder could run without it. The first release uses
AI to summarize articles and links each summary to its original source.

## When a run fails

Each workflow will have default failure behavior suited to its purpose.
Users can override those defaults, and every workflow will offer the
option to retry and finish later. A delayed brief may still be useful
hours later, while a meeting reminder loses its value once the meeting ends.
