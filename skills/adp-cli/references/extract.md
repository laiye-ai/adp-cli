# Extract structured fields

Use extraction for values such as names on ID cards, invoice amounts or contract payment terms. A user saying “OCR” while asking for these values should use `adp extract`. Use `adp parse` when the user also requests full original text, Markdown or layout.

| User intent | Command |
| --- | --- |
| Run a specified extraction app | Pass the known ID with `adp extract FILE --app APP_ID`. Find a named team app with `adp apps list --type extract --source custom --name NAME`. Search both sources when the source is unknown. Ask the user to distinguish identical names. |
| Extract specific fields once | Use `--fields` or `--fields-file` with 1–20 fields. This path returns synchronously. If an app was also named by the user, run its rules and display the requested fields from the result. |
| Extract a known document type | Find a preset with `adp apps list --type extract --source preset --document-type TYPE --json`, then run the returned ID. The CLI also accepts the regional preset aliases below. |
| Improve accuracy, speed or consistency across layouts, or reuse rules | Recommend a custom extraction app. Once the user chooses to create one, save field types, rules and formatting using `adp apps create`, then validate output and processing time on representative samples. [Reusable configurations](apps.md) |

Choose an application or a one-off field list for every extraction command. If no preset matches, use the document and business purpose to choose this invocation's fields. Ask the user when the intended result remains unclear. The CLI validates a missing extraction choice before uploading or submitting files.

```sh
adp apps list --type extract --source preset --document-type "invoice" --json
adp extract ./invoice.pdf --app overseas-invoice --json
adp extract local ./invoice.pdf --app overseas-invoice --json
adp extract url ./invoice-urls.txt --app overseas-invoice --json
adp extract ./invoice-cn.pdf --app domestic-bills --json
adp extract ./agreement.pdf --fields-file ./fields.json --json
```

A one-off field file is a UTF-8 JSON array. Provide 1–20 fields in the desired output order, with a nonblank `name` and optional string `prompt`. Field names must be unique after trimming whitespace and ignoring case. The CLI uses that list for each input file independently. Inline JSON is convenient in Bash, Zsh and PowerShell 7.3 or later. Use `--fields-file` for portability.

```json
[
  {"name": "Contract number"},
  {"name": "Total amount", "prompt": "Return the total including tax"}
]
```

```sh
adp extract ./agreement.pdf --fields '[{"name":"Contract number"},{"name":"Total amount","prompt":"Return the total including tax"}]' --json
adp extract base64 BASE64_CONTENT --fields-file ./fields.json --json
```

Use `base64 -` to read encoded content from stdin. This avoids the command-line length limit for large Base64 documents. Keep the field definitions in a file when stdin carries the document.

```sh
base64 < ./invoice.pdf | adp extract base64 - --fields-file ./fields.json --json
```

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes('invoice.pdf')) | adp.cmd extract base64 - --fields-file fields.json --json
```

The fields path accepts local files, URLs or Base64 content. It supports synchronous processing. Omit `--file-name`, `--pages`, `--parse-task-id`, asynchronous flags and app-specific configuration switches on this path. A file name is available for app-based extraction when the service needs a filename or extension.

## App-based options

Each input is processed independently using the selected application and its processing rules. By default the command calls the synchronous OpenAPI and returns the result. Use `--no-wait` when the user wants to submit work and retrieve the original task later with `adp extract query`. Add `--watch` to that query when waiting for the result. Use `--async` to submit and poll in this invocation. One-off fields run synchronously.

| Option | Applicable documents and behavior |
| --- | --- |
| `--pages 1,3-5` | Select original pages with an application. Card/ID applications accept at most five selected pages. Domestic general bills process the entire file. Native Markdown has one page. |
| `--multi-ticket` | Split multiple tickets within one file for international high-speed and Southeast Asian overseas invoice/receipt apps. Accepts the preset alias or an existing app ID of either type. Splitting is enabled by default when this option is omitted. Use `--multi-ticket=false` to turn it off for this invocation. |
| `--verify-invoice` | China region, domestic general bills only. Pass `--app domestic-bills` or a domestic general bills app ID to verify supported invoice types during extraction. |
| `--translate-field-values` | Classic or high-speed custom extraction, overseas invoices/receipts, purchase orders, and delivery notes. Translates eligible field values to the response language saved with `adp config set --lang zh` or `adp config set --lang en`. |
| `--highlight`, `--confidence` | High-speed custom extraction, international high-speed or Southeast Asian overseas invoices, and delivery notes. Return source positions or field confidence scores; disable these when custom cross-page enhancement is enabled. |
| `--with-recognition-result` | Include per-page recognition for classic custom extraction, purchase orders, and standard overseas invoices/receipts. Omit this option to return no additional per-page recognition results. |
| `--parse-task-id ID` | Reuse a successful asynchronous parse belonging to the same account, tenant and region with an existing standard custom extraction application. Supply `--app APP_ID` and the parse's 32-digit hexadecimal task ID, without file inputs. Any `--pages` selection must exactly match the original parsed pages. The parse must still have its full per-page result. High-speed apps, including those created with `apps create`, do not support this option. Native Markdown and Excel cannot use this path. |

Omitted `--translate-field-values`, `--highlight`, `--confidence` and `--verify-invoice` switches use the application's saved settings. The request defaults for the other two switches differ: eligible overseas invoice apps enable multi-ticket splitting by default, while additional per-page recognition results are off by default. Each switch uses one name: pass it alone or with `=true` to enable it, or use `=false` to disable it for this invocation. For example, `--verify-invoice=false` disables verification, and `--highlight=false --confidence=false` disables those outputs when custom cross-page enhancement requires it. Choose only options that the selected application accepts, including when explicitly disabling an option. One-off fields accept no app-specific switches.

App-based and one-off synchronous requests default to 300 seconds. Use `--timeout SECONDS` from 1 to 900 to adjust the request budget. A synchronous timeout leaves the processing outcome unknown. Query any original task reference before deciding on another submission.

With `--async`, `--timeout` controls the CLI's polling budget after asynchronous submission. It defaults to 900 seconds per task, measured from each successful submission; longer polling budgets are accepted. A worker submits and waits for one original task before starting the next document, so the batch does not share one polling deadline. With `--no-wait`, a worker returns the original reference after submission without polling and moves on; the account's automatic concurrency limit bounds submission requests rather than the number of unfinished service tasks. A timeout or polling error ends only the local wait and retains the original task reference. Results use `files[]` to keep each input associated with its output. Read `data.extraction_result` for actual values and identify missing fields in the answer. See [Batch concurrency and tasks](tasks.md) for account-based automatic concurrency and per-task query budgets.

## Presets for China and Global

The CLI also accepts the following preset keys. Use the connected account's application catalog to check access and discover additional applications.

| Preset key | Document | App ID |
| --- | --- | --- |
| `overseas-invoice` | 海外发票和收据 · Overseas invoices and receipts, international high-speed | `ootb_r3s6t9u2v5w8x1y4z7a0b3c6d9e2` |
| `southeast-asia-invoice` | 海外发票和收据（东南亚版） · Southeast Asian invoices and receipts | `ootb_u2v5w8x1y4z7a0b3c6d9e2f5g8` |
| `overseas-invoice-standard` | 海外发票和收据（标准版） · Overseas invoices and receipts, standard | `ootb_a3f8h1j5k9n2p7q4w6x0y3b5c8d1` |
| `purchase-order` | 采购订单 · Purchase orders | `ootb_m9n2p5q8r1t4v7w0x3y6z9a2b5` |

## China-only presets

Choose presets for the configured account region, not the conversation language or the document's language. If a preset is unavailable in that region, do not invent an application ID or silently switch regions or extraction methods. Use a compatible application supplied by the user, or agree on custom fields.

| Preset key | Document | App ID |
| --- | --- | --- |
| `domestic-bills` | 国内通用票据 · Domestic general bills | `ootb_v9x2y5z8a1b4c7d0e3f6h9j1k4m7` |
| `bank-card` | 银行卡 · Bank cards | `ootb_c2h5k8n1p4q7r0t3v6w9x2y5z8` |
| `hk-macao-permit` | 港澳通行证 · Hong Kong and Macao travel permits | `ootb_n2m5n8p1q4r7t0v3w6x9y2z5a8b1c` |
| `organization-code-certificate` | 组织机构代码证 · Organization code certificates | `ootb_k8m2n5p1q4r7t0v3w6x9y2z5a8b4` |
| `id-card` | 身份证 · Chinese ID cards | `ootb_b7k2m5n8p1q4r7t0v3w6x9y2z5` |
| `household-register` | 户口本 · Household registration books | `ootb_l5k8n1p4q7r0t3v6w9x2y5z8a1b7` |
| `chinese-passport` | 中国护照 · Chinese passports | `ootb_h5m8n1p4q7r0t3v6w9x2y5z8a1b4` |
| `vehicle-registration` | 行驶证 · Vehicle registration certificates | `ootb_j2k5n8p1q4r7t0v3w6x9y2z5a8b1` |
| `bank-account-permit` | 开户许可证 · Bank account opening permits | `ootb_e5k8n1p4q7r0t3v6w9x2y5z8a1b` |
| `driver-license` | 驾驶证 · Driver's licenses | `ootb_f2m5n8p1q4r7t0v3w6x9y2z5a8b` |
| `business-license` | 营业执照 · Business licenses | `ootb_g8k2n5p1q4r7t0v3w6x9y2z5a8b` |
| `vehicle-conformity-certificate` | 车辆合格证 · Vehicle conformity certificates | `ootb_d9m2p5q8r1t4v7w0x3y6z9a2b5c` |

## Verify a Chinese invoice

In China, extract and verify directly from the document with `domestic-bills`.

```sh
adp extract ./invoice-cn.pdf --app domestic-bills --verify-invoice --json
```

When the user already has invoice details, prepare a JSON object for one invoice with `fpNumber`, `fpDate` in `YYYY-MM-DD`, and the required fields below. The default `type_key` is `vat_electronic_invoice_new`. Supply required values as nonempty strings. Read `data.result.fpVerification` for the business verdict and `fpVerificationMsg` for any explanation.

| `type_key` | Additional fields |
| --- | --- |
| `vat_special_invoice`, `vat_electronic_special_invoice` | `fpCode`, `fpNoTaxAmount` |
| `vat_common_invoice`, `vat_electronic_invoice`, `vat_roll_invoice` | `fpCode`, `fpCRC` |
| `vat_electronic_special_invoice_new`, `vat_electronic_invoice_new` | `fpAmount` |
| `motor_vehicle_sale_invoice` | `fpCode`, `fpNoTaxAmount` |
| `used_car_purchase_invoice` | `fpCode`, `fpAmount` |
| `electronic_air_transport`, `electronic_train_ticket` | `fpAmount` |

```sh
adp verify-invoice --input ./invoice-details.json --json
```

A provider verdict of `查验异常` yields `unverifiable`. When the provider supplies a reason in `fpVerificationMsg`, the CLI returns that text in the error and keeps the original result.
