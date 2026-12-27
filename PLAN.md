# PLAN

Phase 1: Workflow schema + executor. Built.  
Phase 2: Validators + retries. `[PARTIAL]` Retries and checks of the workflow file are built; checks of a step's result, beyond its exit code, are not.  
Phase 3: Escalation rules. Not started. Today a run stops, says why on stderr and in its record, and exits nonzero.  
Phase 4: Examples. Built: [examples/orders-report](examples/orders-report/README.md).

Detailed plan for phases 1 and 2: [docs/plans/2026-12-26-command-execution.md](docs/plans/2026-12-26-command-execution.md).
