# Batch processing, tasks, and usage

## Batch concurrency

`adp parse`, `adp extract`, `adp classify`, and `adp task` default to 3 concurrent items per CLI invocation. Use `--concurrency N` with a positive integer. Set it to `1` for sequential requests or polling. The service schedules accepted asynchronous tasks independently. The compatible `adp query` command uses the same query concurrency settings.

This is a client request setting, not an account processing limit or a queue-size guarantee. Multiple CLI invocations can add more concurrent requests. Do not infer a fixed account limit from the default `3`; use the account's actual service responses when adjusting concurrency. A workflow invocation uploads its materials and submits one business case, rather than one workflow run per file.

```sh
adp extract ./invoices --app overseas-invoice --concurrency 2 --json
```

## Submit and query tasks

For parsing, app-based extraction, classification, and workflows, `--async` submits a task and waits up to 60 seconds by default. Set `--wait-timeout` to adjust the polling window. Use `--no-wait` to return the original `task_ref` immediately. `--export` saves the JSON response as a manifest for later queries.

```sh
adp extract ./invoice.pdf --app overseas-invoice --no-wait --export ./tasks.json
adp task --file ./tasks.json --watch --concurrency 1 --json
adp task extract TASK_ID --watch --json
```

`adp task` defaults to `--action query`. Provide exactly one identifier form per invocation:

| Identifier form | Example |
| --- | --- |
| Task type and one or more IDs | `adp task extract TASK_ID_1 TASK_ID_2 --json` |
| Saved task manifest | `adp task --file ./tasks.json --json` |
| Complete original reference | `adp task --task-ref '{"kind":"parse","id":"TASK_ID"}' --json` |
| Workflow run ID | `adp task --run-id RUN_ID --json` |
| Document task ID and type | `adp task --task-id TASK_ID --task-type parse --json` |

Inline JSON examples use shell quoting supported by Bash, Zsh, and PowerShell 7.3 or later. Use a saved manifest with `--file` when inline quoting is inconvenient.

Use `task_ref.kind` and `task_ref.id` for an unfinished task. Supported kinds are `parse`, `extract`, `classify`, and `workflow`. `--task-type` accepts the document kinds `parse`, `extract`, and `classify`; use `--run-id` for a workflow. `--watch` polls within the waiting window. For `status: pending`, a wait timeout, or a polling error, keep the original reference for follow-up. For synchronous parsing, extraction, and classification, use the returned `data` directly.

`adp query` remains a query-only compatibility command. Existing commands such as `adp query extract TASK_ID` and `adp query --file ./tasks.json --watch` continue to work.

## Cancel an unclaimed document task

Set `--action cancel` only when the user wants to cancel the specified document task. Cancellation supports parsing, extraction, and classification tasks that have not been claimed for processing. Workflow runs support queries only through `adp task`.

```sh
adp task parse TASK_ID --action cancel --json
adp task --file ./tasks.json --action cancel --concurrency 1 --json
```

Do not combine cancellation with `--watch`. Cancellation does not create or resubmit a task. Each batch entry retains its original `task_ref`.

For a successful cancellation, `files[i].status` is `succeeded` and `files[i].data.cancelled` is `true`. Read `files[i].data.status` for the actual task state. An already cancelled task keeps its original cancelled result. If a task has been claimed, expired, or finished, the result retains its actual state and returns `TASK_NOT_CANCELLABLE`. Do not report a cancellation as complete unless the response confirms it. A workflow cancellation request returns `TASK_CANCELLATION_UNSUPPORTED`.

A successful query of cancelled tasks returns exit code `0`, including a batch mixed with succeeded items when no item has an `error` or `query_error`; read each task's actual state from `files[]`. Cancellation does not supply an estimated credit amount.

## Results and usage

For document batches, check each `files[]` item for its status, data, or error. Preserve successful results in a partially successful batch. Use `usage.credits_consumed` or `recorded_credits` when returned. These reflect recorded credits. `usage.num_pages` and `usage.billing_breakdown` can accompany the result. `usage_status: unavailable` means the credit amount was unavailable in this response. An explicit numeric zero is a recorded value.

Document batch entries retain `index` and `input` so results can be traced to the submitted source. Directory input is expanded to matching files recursively, and repeated paths or URLs are deduplicated before processing. Report the input count and each item's outcome, distinguishing accepted, pending, completed, and failed work. Duplicate inputs, an accepted task, or a successful HTTP response do not prove additional completed work. For a workflow, count the submitted materials separately from the single workflow run.

Preserve returned field names, values, and line-item relationships. Label any summary, calculated total, or business judgment separately, and make missing fields or inconclusive verification results visible. `--export` writes the JSON response; a spreadsheet or other presentation requires a separate host capability. Keep source identifiers when presenting results in a table or combining them into an output file.

Recover per item. Query pending items with their original task references, retain completed data, and inspect failed items before deciding whether to submit them again. A wait timeout or `query_error` describes the waiting or query step and does not establish that processing failed. For ambiguous submission errors, follow [Troubleshooting](connection.md#errors-and-exit-codes) before making another paid request.
