# Batch processing, task queries, and usage

## Batch concurrency

For multiple inputs, `adp parse`, `adp extract` and `adp classify` automatically read the account's concurrency allowance. Multiple task queries and cancellations use the same policy. The allowance is cached for 24 hours and bound to the API Key, service URL and tenant. If a refresh fails, the CLI retains a valid previously recorded allowance for that same connection; without a valid response or matching cache, it falls back to `1`. A single input runs at `1` without fetching the allowance.

Effective concurrency is the smaller of the input count and the account allowance. The CLI schedules processing, queries and cancellations automatically; no manual concurrency option is needed. The allowance is a shared account limit, not a reservation of idle processing slots for this invocation. Other CLI invocations and clients may use the same account. Queue capacity and request-frequency limits are separate.

For synchronous processing, each worker waits for its current document's response before starting the next. With `--async`, each worker submits a document and polls that original task until it ends, pauses, or its waiting budget expires, or polling fails, before starting another document. With `--no-wait`, workers move on after submission: automatic concurrency only bounds simultaneous submissions, so the whole batch may eventually be queued and the number of unfinished service tasks may exceed the account's execution allowance. A waiting timeout or polling error also releases only the local worker; the original task may still be processing.

```sh
adp extract ./invoices --app overseas-invoice --json
```

## Submit and resume in the same business group

For parsing, app-based extraction and classification, `--no-wait` submits asynchronously and returns each original `task_ref`. `--export` saves the JSON response as a manifest for later queries. Use the business group that matches `task_ref.kind`.

| Original `task_ref.kind` | Read the current result | Wait for completion |
| --- | --- | --- |
| `parse` | `adp parse query TASK_ID` | `adp parse query TASK_ID --watch` |
| `extract` | `adp extract query TASK_ID` | `adp extract query TASK_ID --watch` |
| `classify` | `adp classify query TASK_ID` | `adp classify query TASK_ID --watch` |

```sh
adp extract ./invoice.pdf --app overseas-invoice --no-wait --export ./tasks.json
adp extract query --file ./tasks.json --watch --json
adp extract query TASK_ID_1 TASK_ID_2 --json
```

A query without `--watch` reads the current status once. Adding `--watch` polls each original task within its own waiting budget, starting when its worker begins watching it. Both forms preserve the task's original ID. Choose one identifier form per invocation, using positional IDs, `--file` or `--task-ref`. Combining positional IDs with `--file` produces a parameter error. Use a returned reference directly with its matching command.

```sh
adp parse query --task-ref '{"kind":"parse","id":"TASK_ID"}' --json
```

Inline JSON examples use shell quoting supported by Bash, Zsh and PowerShell 7.3 or later. A saved manifest with `--file` is useful when inline quoting is inconvenient.

The query command accepts the current CLI's exported `files[]` manifest, task reference objects and the v1 array form shown below. A v1 entry identifies its task with `task_id`; the business group supplies the type. Entries with no accepted task ID carry submission failures and should be reviewed separately.

```json
[
  {"path":"invoice.pdf","task_id":"TASK_ID"}
]
```

When a manifest contains references from several business groups, each query selects its own kind and reports `skipped_tasks` with warnings for other kinds and entries with no accepted task ID. Run the corresponding other query commands for those references. An explicit `task_ref` must match the selected business group. Keep the original reference after `pending`, a wait timeout or a polling error. Synchronous parsing, extraction and classification return the result in `data` directly.

## Waiting budgets

Use `--timeout SECONDS` to set the time limit for the current execution mode. Synchronous parsing, extraction and classification default to a 300-second request budget. Parsing and extraction accept an explicit synchronous timeout from 1 to 900 seconds.

With `--async`, `--timeout` sets the polling budget and defaults to 900 seconds per task, starting after that task is successfully submitted. Longer polling budgets are accepted. It is not a total batch deadline; a batch can take longer as workers start later files. Each task queried with `--watch` likewise receives its own 900-second default budget when its worker starts watching, adjustable with `--timeout`. Reaching the budget retains the original task reference and does not cancel processing. `--no-wait` performs no result polling, so there is no result-waiting budget in that mode.

The Python CLI accepts `--no-wait` by itself for background submission. Scripts may also pass the v1 pair `--async --no-wait`. One-off fields return synchronously. Use app-based extraction for supported asynchronous processing.

## Cancel an unclaimed document task

Use `cancel` within the matching document group when the user wants to stop a specific queued task that has not been claimed for processing.

```sh
adp parse cancel TASK_ID --json
adp extract cancel --file ./tasks.json --json
adp classify cancel TASK_ID --json
```

Cancellation keeps each original `task_ref`. Query it afterwards with the corresponding `query` command to confirm its current state.

For a successful cancellation, `files[i].status` is `succeeded` and `files[i].data.cancelled` is `true`. Read `files[i].data.status` for the actual task state. An already cancelled task keeps its original cancelled result. If a task has been claimed, expired or finished, the result retains its actual state and returns `TASK_NOT_CANCELLABLE`. Report cancellation complete when the response confirms it.

A successful query of cancelled tasks returns exit code `0`, including a batch mixed with succeeded items when every item has no `error` or `query_error`. Read each task's actual state from `files[]`. Cancellation does not supply an estimated credit amount.

## Results and usage

For document batches, check each `files[]` item for its status, data, or error. Preserve successful results in a partially successful batch. Use `usage.credits_consumed` or `recorded_credits` when returned. These reflect recorded credits. `usage.num_pages` and `usage.billing_breakdown` can accompany the result. `usage_status: unavailable` means the credit amount was unavailable in this response. An explicit numeric zero is a recorded value.

Document batch entries retain `index` and `input` so results can be traced to the submitted source. Directory input is expanded to matching files recursively, and repeated paths or URLs are deduplicated before processing. Report the input count and each item's outcome, distinguishing accepted, pending, completed, and failed work. Duplicate inputs, an accepted task, or a successful HTTP response do not prove additional completed work.

Preserve returned field names, values, and line-item relationships. Label any summary, calculated total, or business judgment separately, and make missing fields or inconclusive verification results visible. `--export` writes the JSON response; a spreadsheet or other presentation requires a separate host capability. Keep source identifiers when presenting results in a table or combining them into an output file.

Recover per item. Query pending items with their original task references, retain completed data, and inspect failed items before deciding whether to submit them again. A wait timeout or `query_error` describes the waiting or query step and does not establish that processing failed. For ambiguous submission errors, follow [Troubleshooting](connection.md#errors-and-exit-codes) before making another paid request.
