# ADP CLI guide

Use ADP CLI v2 from a terminal. Pass a local path or accessible HTTP(S) URL directly to the command. The CLI uploads local files. Use `--json` on business commands for structured results and `adp <command> --help` for supported options. Use the saved credentials or the `ADP_API_KEY` environment variable.

## Choose a command

| Task | Command and reference |
| --- | --- |
| Read the document, select pages, or classify document types and page ranges | `adp parse` or `adp classify`. [Parsing and classification](references/parse.md) |
| Extract structured fields from a known document type | Use `adp extract --app` with the regional preset key or a supplied application ID. [Extraction and presets](references/extract.md) |
| Extract a specific field list or let ADP recommend fields | Use `adp extract --fields`, `--fields-file`, or pass the file alone for automatic selection. [Extraction and presets](references/extract.md) |
| Verify a Chinese invoice | Use `adp verify-invoice` with existing invoice details, or verify during `domestic-bills` extraction. [Extraction and presets](references/extract.md#verify-a-chinese-invoice) |
| Run financial report extraction, accounts payable, or expense reimbursement | Use `adp workflow` with the matching template key and the files for one business case. [Workflows](references/workflow.md) |
| Query a task, cancel an unclaimed document task, set batch concurrency, or interpret usage and partial results | [Batch processing, tasks, and usage](references/tasks.md) |
| Get an API Key, confirm the account region, check for an update, or investigate an error | [Connection, upgrades, and troubleshooting](references/connection.md) |

Parsing, app-based extraction, classification, and workflows run synchronously by default. When execution already returned a task reference, pass that reference to `adp task` for the result. `adp query` remains a query-only compatibility command.

Choose by the result the user wants. Reading or searching a contract calls for parsing; collecting invoice numbers, dates, amounts, or purchase-order lines calls for extraction. A request for a complete payable or reimbursement review may call for a workflow. Clarify an ambiguous business goal before choosing a review workflow. Known document types can go directly to extraction without a preliminary parse or classification.

Keep the association between each input and its result, and distinguish returned business values from your summaries or calculations. For feedback, attachments, recovery, and credit questions, see [Connection, upgrades, and troubleshooting](references/connection.md).
