# 0004 — Use Google Cloud and Supabase for remote briefs

Updated by [0005 — Local n8n](0005-local-n8n.md). Remote hosting is deferred.

## Context

The daily brief must run independently of the Mac. The job is short, but
the phone and CLI may need the results days later. Aim for free-tier
usage and limit the number of infrastructure providers to keep setup simple.

## Decision

Use Google Cloud Scheduler to start a Cloud Run Job. Both the job and
the Mac record runs in one Supabase PostgreSQL history. Published briefs
go to private Supabase Storage. See [run history and storage](0002-history-and-artifacts.md).
AI provider selection is independent of hosting.

Use a monthly [Cloud Run spend cap](https://docs.cloud.google.com/run/docs/jobs-cost-optimization)
to pause workloads automatically. Confirm the amount before deployment.
The [cap applies to one service](https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps)
and enforcement can lag. Overages can still be billed. Account separately
for scheduling, builds, image storage, networking and external AI calls.

## Alternatives and tradeoffs

One provider would simplify access management. Splitting compute and
storage allows an on-demand Python job and managed PostgreSQL while keeping
the two sets of resources independently replaceable. This adds credentials
and potential cross-provider transfer costs. Railway Free was considered
for its no-card cutoff but would require a separate scheduling mechanism.

Test timeouts and bounded retries. If a job stops during publication,
check whether the destination accepted the brief before retrying. If
the outcome is unknown and a retry risks duplication, preserve the
uncertainty in history and alert the user.
