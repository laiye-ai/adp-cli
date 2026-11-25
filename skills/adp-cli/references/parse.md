# Parse and classify documents

Use parsing for full text, tables and layout needed for reading, translation or a knowledge base. When a user says “OCR” and asks only for amounts, dates or identification numbers, use `adp extract`.

```sh
adp parse ./report.pdf --json
adp parse local ./report.pdf --json
adp parse url ./document-urls.txt --json
adp parse ./report.pdf --mode agentic_v2 --pages 1,3-5 --json
adp parse ./report.pdf --remove-header-footer --highlight --json
adp parse ./stamped-scan.pdf --recognize-stamps --no-wait --json
```

| Mode | When to use |
| --- | --- |
| `fast_vlm` | Default. Enhanced parsing 2.0 for scanned files, complex layouts and multiple tables. |
| `agentic` | Mixed layouts, illustrations and varied content. |
| `agentic_v2` | Complex layouts or documents with structured tables and formulas. |
| `thai_ocr` | Primarily Thai-language documents. |

Parsing uses the built-in document parsing capability. The default mode is `fast_vlm`. The explicit `local` form accepts local files or a directory. `url` accepts an HTTP(S) file URL or a UTF-8 list with one URL per line. `base64` accepts one or more document contents and uses `--file-name` to provide the extension when needed. Each content is processed independently. Use `base64 -` to read one document from stdin and avoid command-line length limits.

Page numbers start at 1 and refer to the original document. Omit `--pages` for all pages. Parsing explicitly disables source locations, header/footer removal and stamp recognition by default, regardless of the saved application settings. Each switch uses one name: pass it alone or with `=true` to enable it, or use `=false` to disable it. For example, `--highlight` enables text and table source locations, while `--highlight=false` keeps them disabled. Returning locations can add processing time and is supported by `fast_vlm`, `agentic` and `agentic_v2`. `--remove-header-footer` removes recognized headers, footers and page numbers with `agentic` or `agentic_v2`. Enabling it without selecting a mode chooses `agentic_v2`. `--recognize-stamps` asks for stamp text and positions when the deployment and input support them. When the service produces stamp crops, the result includes image URLs. `--file-name` supplies a filename including an extension for Base64 content or a file URL whose name cannot be inferred.

The default issues a synchronous request for each file and returns the result. Synchronous parsing defaults to a 300-second request budget; set `--timeout` to 1–900 seconds to adjust it. For work continuing in the background, use `--no-wait` and save the task reference for `adp parse query`. For an asynchronous task that the CLI should poll, use `--async`. In that mode, `--timeout` sets the polling budget and defaults to 900 seconds per task; longer polling budgets are accepted. A worker submits one document and waits for that original task before starting another. Its polling budget starts after successful submission, rather than sharing a batch deadline. A timeout or polling failure ends only its local wait. A synchronous timeout leaves the outcome unknown. See [Batch concurrency and tasks](tasks.md) for automatic account-based concurrency and the submission-only behavior of `--no-wait`.

## Classify a document or packet

Use classification to determine a file's document type, such as an invoice or contract, or to locate each material in a mixed packet. Each PDF, JPEG or PNG input is processed independently. Use `adp apps list --type classify` to find a classification app created by the current account with the required categories. If none fits, define the categories in a JSON array or an object with `classify_types`, then create an app with `adp apps create --type classify --name NAME --config categories.json`. Pass its returned `app_id` to `classify`. If the type is already known and the goal is field values, proceed directly to extraction. [Application configurations](apps.md)

```sh
adp apps list --type classify --json
adp classify ./document.pdf --app CLASSIFICATION_APP_ID --json
adp classify ./mixed-documents.pdf --app CLASSIFICATION_APP_ID --pages 3,5 --json
```

Classification returns synchronously by default. Omit `--pages` to classify all pages; `--pages 3,5` classifies only original pages 3 and 5. For background processing, pass `--no-wait`, save the returned `files[].task_ref`, and use `adp classify query TASK_ID` to retrieve that original task. Add `--watch` to wait for it, or use `--async` to submit and poll in the same invocation. Cancel an unclaimed classification task with `adp classify cancel TASK_ID`.

In each CLI `files[]` entry, `data.segments` lists materials with their document types and original page numbers; `data.unclassified_pages` lists pages that could not be classified. Report mixed packets by material. To determine a single type for the whole file, classify every page and report one type only when all pages belong to that category. If multiple categories appear or any pages remain unclassified, list the relevant pages and mark the whole file's type as needing confirmation.
