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
original instruction event, and one of `closeout`, `report_only` or `unclear`.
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

The independent Brain execution turn archives the exact existing work. Asana
completion and relocation to the existing local month section require their
own verified readbacks. A uniquely matched Brain card without an Asana
reference receives a verified local update. Missing, conflicting, or stopped
work cards leave a specific archive item in the receipt. Transient failures
retry within the original authorization. Uncertain writes are read back
without sending another write. The original window may already be gone while
any of these items remain pending.

`report-status` records acceptance, delivery and Brain's final answer.
`continuation-status` includes the independent `window` and `archive` states
and receipts. Only verified receipts establish the corresponding side effect.
Direct `continuation-propose` keeps its existing action order, including
support for waiting for a future result.

On upgrade, stored authorized continuations keep their existing authority and
receipts. An unfinished proposal without an authorization remains blocked and
can still be read. Retrying the original request returns the existing receipt.

## Verification

The isolated browser fixture exercises the existing work composer, shipped
CLI, authenticated HTTP report, independent continuation and receipt page.
The fixture supplies scripted Brain decisions and synthetic Asana and native
window adapters. Python tests also cover the original failed wording, reversed
order, unconstrained paraphrases, report-only inputs, specialist and tool
sources, formal approval, stale bindings and retry deduplication. A separate
live-model test is needed to validate interpretation.
