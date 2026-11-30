# Brain work closeout

The existing logged-in Pilot work conversation is the entry point. The user
gives one instruction in that work. Brain reads the original words and context
to decide whether it is a request to close out, a report only, or a request
that needs more information. Pilot does not interpret the wording.

Ordinary conversation is recorded for synchronization. When the original
instruction requests a report to Brain, the worker uses `report-context` and
`report`, referencing the original work instruction and the saved result
events. The report stays read-only. Worker output, Pilot dispatches, tool
messages and quoted content are evidence. They carry no new user authority.

## One report, one scoped continuation

In the original report turn Brain uses `continuation-plan` with the report ID,
original instruction event, and one of `closeout`, `close_only`, `report_only` or `unclear`.
For closeout, Pilot checks the exact work, session, thread, binding generation,
source revision and current instruction event. Brain submits the checked
actions using `continuation-propose --reported`. A report waiting for the
original Brain or an unsubmitted plan stays in the report ledger.

After the original Brain has authorized closeout and receipt of the original
report is verified, Pilot can close the exact idle worker window and read back
absence for its binding generation. Pilot also checks active work, new owner
input, formal approval, and other tabs in the window. If Claude produces
further results or commentary, Brain reviews those exact saved events first.
The separate status queries and final summary can have different Claude
message and request IDs. Brain distinguishes these updates from new work.
Pilot rechecks the reviewed event IDs before acting.

When the report calls for archival, Pilot stages one `brain_archive` turn
for the original Brain. Its stable ID, exact source evidence, and any existing
work card and Asana mapping are available in the continuation receipt. Brain
uses its own authorized tools to read the existing records, apply any missing
changes, and read back the result. The same contract applies when the original
window is already closed. The Pilot service has no Asana client or credential
requirement.

Brain stores its own readback or a concrete blocker with
`continuation-archive` in the archive turn, or in a later operator turn in the
same Brain. A pending result remains in `pendingArchives` and can be resumed
from the same receipt. The outbox schedules a single archive turn for that
receipt. Before retrying external work, Brain checks present state and
incident evidence so it can record an already completed archive without
replaying a write.

`report-status` records acceptance, exact delivery and the final answer.
`continuation-status` shows the native window receipt separately from the
Brain-owned archive state. Completed legacy action receipts remain readable.
The service preserves old archive attempts and their scope as evidence and
hands unfinished archival work to Brain without executing the old action.
Direct `continuation-propose` continues to support waiting for a result,
verification and exact window closure.

## Verification

The isolated browser fixture exercises the existing work composer, shipped
CLI, authenticated HTTP report, independent continuation and receipt page.
The fixture supplies scripted Brain decisions, synthetic archive readbacks
and native window adapters. Python tests also cover separate Claude status
queries and final replies, report-only inputs, a genuine newer delivery,
specialist and tool sources, formal approval, stale bindings and duplicate
archive attempts. A separate
live-model test is needed to validate interpretation.
