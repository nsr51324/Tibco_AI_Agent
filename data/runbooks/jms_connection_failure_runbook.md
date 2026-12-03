# Runbook: JMS Connection Failure (TIBCO BW5 / EMS)

## Scope
Applies when BW5 applications report `javax.jms.JMSException`, `Connection reset by peer`, `Failed to connect to EMS`, or `Session is closed`.

## Read-Only Diagnostic Steps
1. Check `get_logs_by_date` or `get_incident_window` around the first `JMS` error to see whether `EMS` FT heartbeat warnings (`WARN`) preceded the disconnect.
2. Verify whether multiple BW5 servers (for example `MTB01` and `REC01`) lost connectivity at the same timestamp, indicating a shared network or EMS primary interruption rather than a single engine fault.
3. Inspect logs immediately after the failure for `reconnected` or `connected to standby` messages confirming EMS Fault-Tolerant failover completion.
4. Check Linux interface or network-link logs on the host servers for packet drops or link-down events.

## Escalation Criteria
- Escalate to Middleware / Network On-Call with the exact Event IDs and timeline if reconnection did not succeed within 60 seconds or standby confirmation is absent.
- Do not restart BW5 engines or purge queues without change-control approval.
