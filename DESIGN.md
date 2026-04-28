
__author__ = "Florial Jean Baptiste"
__credit__ = "codex"

# Retry with Back-off

## How It Works

The Coordinator sees every task result, owns the work queue, and is the only component with a global view of the step. Today it does one thing with a failure: raise and abort. The proposal gives it a second option: reset the task and re-enqueue it after a delay.

Tasks stay unaware of retry. A task fails by raising an exception; the Coordinator decides whether that failure is final.

### Configuration

Retry is opt-in on `Spec`:

```yaml
steps:
  ingest:
    - name: download cosmic data
      source: https://api.example.com/cosmic/v44.json
      destination: cosmic.json
      retry:
        max_attempts: 4      # total attempts including the first run
        delay: 2.0           # seconds before first retry
        backoff: 2.0         # multiplier per attempt (2s → 4s → 8s)
        max_delay: 60.0      # cap so backoff doesn't run away
        jitter: true         # ±25% randomisation to spread thundering herds
```

Minimal form: `retry: { max_attempts: 3 }`. Omitting `retry` preserves today's fail-fast behaviour.

### Runtime behaviour

**Happy path** — unchanged. The lifecycle is `PENDING_RUN → RUNNING → PENDING_VALIDATION → VALIDATING → DONE`.

**Failure with budget remaining** — `@report` marks the task `FAILURE` and returns it. `_process_done_tasks()` calls `_schedule_retry(task)`: resets state to `PENDING_RUN`, clears manifest timestamps/failure/artifacts, clears any specs generated during the failed attempt, increments `attempt`, and stores `(task, retry_at)` in `_pending_retries`. The abort event is not set; sibling tasks continue.

**Between retries** — `_process_pending_retries()` runs each polling iteration. Tasks whose back-off has elapsed are re-enqueued; workers pick them up identically to a fresh task.

**Budget exhausted** — `_shutdown_event` is set and the same `TaskRunError` / `TaskValidationError` is raised as before.

**Manifest** — `TaskManifest` gains `attempt: int = 1`. The manifest always reflects the most recent attempt. Intermediate failures are not persisted.

### State machine

No new states. Retry reuses `PENDING_RUN`.

```
PENDING_RUN ──► RUNNING ──► PENDING_VALIDATION ──► VALIDATING ──► DONE
                   │                                    │
                   │  (failure, budget remains)         │
                   └──────────────────────────────────► PENDING_RUN  [after delay]
                   │
                   │  (failure, exhausted)
                   └──────────────────────────────────► step FAILURE
```

### Abort ownership

`@report` no longer calls `abort.set()` on exception — it only records `FAILURE` and returns the task. The Coordinator sets `_shutdown_event` once, when a failure is final. Side-effect: a task using `context.abort` for cooperative cancellation won't be interrupted by a sibling's transient failure.

### What changes

| Component | Change |
|---|---|
| `task/retry.py` | New — `RetryConfig` Pydantic model with delay computation |
| `task/model.py` | `Spec.retry: RetryConfig \| None = None` |
| `manifest/model.py` | `TaskManifest.attempt: int = 1` |
| `task/task_reporter.py` | Remove `abort.set()` from exception handler |
| `step/coordinator.py` | `_should_retry`, `_schedule_retry`, `_process_pending_retries`; main loop calls `_process_pending_retries`; `_shutdown_event` set on final failure |

---

## Alternatives Rejected

**Retry inside `@report` or `run()`** — workers would sleep during back-off, occupying a slot for the whole delay period. One flaky task with a 30 s delay eats 20 % of a 5-worker pool. The Coordinator polling approach releases the worker immediately.

**New `PENDING_RETRY` state** — adds surface area across `get_next_state()`, `get_execution_method()`, `READY_STATES`, and every state switch for a purely orchestration concern. `PENDING_RUN` + `manifest.attempt` is sufficient.

**Build a fresh task object** — the Coordinator keys everything on task name. Replacing the object complicates manifest continuity and subtask tracking. Resetting in place is simpler.

**Global retry defaults** — different tasks have different failure profiles. Per-task opt-in keeps the decision close to the task's semantics and avoids silently retrying non-idempotent work.

---

## Open Questions

**1. Abort and long-running tasks** — tasks using `context.abort` for cooperative cancellation no longer stop on a sibling's transient failure. Acceptable for now; a future `step_abort` event could separate "step is truly failing" from per-task abort.

**2. Validate-only retry** — when `validate()` fails, the task re-runs from `run()`. If `run()` is expensive and the validation failure was transient, a `retry_from: validate` option would be cheaper. Left as a future extension.

**3. Idempotency** — retry assumes re-running `run()` is safe. Tasks writing to append-only sinks would duplicate output. Documentation is the minimum guard; a `idempotent` spec field could enforce it later.

**4. Manifest history** — `attempt: int` signals that retry happened but drops intermediate failure reasons. A `retry_log: list[str]` or `attempts: list[AttemptRecord]` field would improve post-mortem analysis. Not implemented yet.

**5. Total step duration** — aggressive settings (`max_attempts=5, delay=60, backoff=2`) can add 15+ minutes for one task. A `timeout_seconds` on `RetryConfig` would bound this. Out of scope for now.

**6. Subtask interaction** — subtask retry (a generated child fails) works correctly; the parent waits in `WAITING_FOR_SUBTASKS` until the child reaches `DONE`. Validate-failure retry when subtasks were already published is blocked: `_should_retry()` returns `False` if the failure came from `validate()` and the task already has entries in `_task_subtasks`, since retrying from `run()` would raise `TaskDuplicateError`.

---

## What Remains Before Merge

- [ ] End-to-end test: worker fails once, succeeds on retry (validates multiprocessing boundary).
- [ ] Decide whether intermediate failure reasons belong in the manifest now (`retry_log`) or stay deferred.
- [ ] Document idempotency expectations in the `Spec.retry` docstring.
- [ ] Consider validation-only retry mode as a future extension.
- [ ] Decide whether subtask-generating parents need attempt-scoped spec publication before validation retry can be enabled.
