# ADP CLI guide

Use ADP CLI v2 from a terminal. Pass a local path or accessible HTTP(S) URL directly to the command. The CLI uploads local files. The explicit input forms are `local PATH` and `url URL_OR_LIST` within each document group. Use `--input-list -` to read a file list from stdin. Use `--json` on business commands for structured results and `adp <command> --help` for supported options. Use the saved credentials or the `ADP_API_KEY` environment variable.

Run `adp skills show extract` to read one topic with its command help. Use `adp schema` for the installed command tree and option descriptions in the configured region. Use `adp schema apps create` when only one command is needed. Command discovery and guide reading work offline. Save the region, service URL, tenant, and language with `adp config set`; business and discovery commands use those settings without connection flags. Each command's `--help` groups options by purpose. `--json` controls the output of the current invocation and remains available on business commands. [Connection settings](references/connection.md)

Run `adp config` (equivalent to `adp config get`) to inspect the effective settings. JSON output uses `api_base_url` for the service URL. Use `adp config check` for an online connectivity and authentication check when needed.

## Choose a command

| Task | Command and reference |
| --- | --- |
| Read document content, determine a file's document type, or locate materials in a mixed packet | `adp parse` for content; `adp classify` for document types and original page ranges. [Parsing and classification](references/parse.md) |
| Extract structured fields from a known document type | Use `adp extract --app` with the regional preset key or a supplied application ID. [Extraction and presets](references/extract.md) |
| Extract a specific field list | Use `adp extract --fields` or `--fields-file` for one-off extraction. [Extraction and presets](references/extract.md) |
| Find a named app, inspect its fields, or save a reusable extraction or classification configuration | `adp apps list/get/create`. Editable custom extraction apps also support update/delete. [Applications](references/apps.md) |
| Verify a Chinese invoice | Use `adp verify-invoice` with existing invoice details, or verify during `domestic-bills` extraction. [Extraction and presets](references/extract.md#verify-a-chinese-invoice) |
| Query a task, cancel an unclaimed document task, understand automatic concurrency, or interpret usage and partial results | [Batch processing, tasks, and usage](references/tasks.md) |
| Get an API Key, confirm the account region, check for an update, or investigate an error | [Connection, upgrades, and troubleshooting](references/connection.md) |

Parsing, app-based extraction, and classification run synchronously by default. Resume accepted work in its business group with `adp parse query`, `adp extract query` or `adp classify query`. Add `--watch` to poll the original tasks. Document groups also provide `cancel` for unclaimed pending tasks. [Task references and waiting](references/tasks.md)

Choose by the result the user wants. Reading or searching a contract calls for parsing; collecting invoice numbers, dates, amounts, or purchase-order lines calls for extraction. Use classification to determine document types or locate materials in a mixed packet. Known document types can go directly to extraction without a preliminary parse or classification.

Keep the association between each input and its result, and distinguish returned business values from your summaries or calculations. For feedback, attachments, recovery, and credit questions, see [Connection, upgrades, and troubleshooting](references/connection.md).
