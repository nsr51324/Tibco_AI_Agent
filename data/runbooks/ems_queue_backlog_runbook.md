# Runbook: EMS Queue Backlog & Overflow Risk

## Scope
Applies when EMS or Hawk logs report `queue backlog`, `queue full`, `consumer inactive`, `overflow risk`, or rising pending message `depth:`.

## Read-Only Diagnostic Steps
1. Search recent `EMS`, `HAWK`, and `PERFORMANCE` log events to identify the affected destination name and when pending message depth started climbing.
2. Check for `consumer inactive`, `thread exhausted`, or `OutOfMemoryError` messages on downstream BW5 consumer applications.
3. Correlate queue depth growth with slow downstream HTTP or database calls (`DATABASE` / `HTTP` timeouts).
4. Verify via read-only EMS monitoring (if configured by operations) whether consumers are connected and whether `overflow` thresholds were breached.

## Escalation Criteria
- Escalate to Application & EMS Support with the destination name, peak depth timestamp, and Event IDs if backlog grows continuously for more than 5 minutes.
- Never purge production EMS queues without explicit business owner sign-off.
