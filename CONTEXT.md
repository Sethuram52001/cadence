# Cadence

Cadence helps people automate recurring activities and delegate one-off requests.

## Language

### Workflows and settings

- **Workflow template** — A reusable definition of what an activity does and which inputs it accepts. The workflow supplies the values for those inputs.
- **Workflow** — A named activity based on a workflow template, with its own identity, settings, permissions and run history. Its settings can be inherited or set explicitly.
- **Shared settings** — User preferences for an activity that workflows based on the same template can inherit. They belong to the user and are separate from the template and individual workflows.
- **Override** — A value set on a workflow that takes precedence over an inherited value for the same setting.
- **Model fallback** — One optional alternative model configured for an AI step if its selected model remains unavailable after safe retries. The alternative needs permission to process the same inputs.

### Execution

- **Runner** — The process that executes workflow steps. A persistent local **daemon** handles manual and scheduled work on the Mac. An on-demand job handles remote work.
- **Run** — One execution of a workflow for a single request or trigger, including its retries. A run begins when execution starts.
- **Run history** — The authoritative record of local and remote executions in Supabase PostgreSQL, including outcomes, attempts, deliveries and references to saved artifacts.
- **Attempt** — One try at an operation within a run.
- **Retry** — Another attempt at unfinished work in the same run. A user initiates a **manual retry**. Cadence initiates an **automatic retry**.
- **Rerun** — A fresh execution of the workflow that starts a new run.

### Scheduling

- **Schedule** — A rule for when to start a workflow.
- **Local schedule** — A schedule the Mac owns. On startup or wake, the Mac checks for eligible overdue work. Execution requires access to Supabase.
- **Remote schedule** — A schedule that must run independently of the Mac. Waking the Mac does not trigger local catch-up for it.
- **Scheduled occurrence** — One instance of a schedule, such as Monday's 8 AM reminder. Each occurrence has at most one run.
- **Manual run** — A run the user starts directly. **Run now** starts an independent run. **Run early** starts the run for an upcoming occurrence the user explicitly selects.
- **Scheduled time** — The time a schedule specifies for a workflow to start.
- **Start delay** — How late a run starts relative to its scheduled time. An early or on-time start has no delay.

### Results and delivery

- **Artifact** — A result produced by a run, such as a technology brief. The same artifact can reach multiple destinations.
- **Destination** — Where an artifact should go, such as a file path or an email address.
- **Delivery** — The operation of making one artifact available at one destination. A delivery can have multiple attempts.
- **Partial success** — A run outcome in which some intended deliveries succeeded and others failed after retries ended.

### Interaction

- **Assistant** — An optional, named interface through which a user interacts with Cadence.
