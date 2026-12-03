# Laiye ADP CLI and document processing skill

**English** · [简体中文](README_CN.md)

## What is ADP?

Laiye Agentic Document Processing (ADP) is a platform for processing business documents. It can parse text and tables, extract fields, classify documents, and link values back to their location on the page. Preset apps handle common documents such as invoices, orders, and identity documents. You can also define your own fields for contracts, reports, and other documents.

With the skill installed, you can give an AI assistant a file and describe the result you want. For example, ask it to extract invoice numbers, dates, and amounts from a folder of invoices and put them in a table.

This repository contains the CLI, the agent instructions in [SKILL.md](SKILL.md), and the guide bundled with the CLI. The CLI and the skill are installed separately. The skill works with agents that can run terminal commands and read files. Run `adp skills` to find the guide that matches your installed CLI, including its commands, regional presets, and processing limits. The platform also offers configuration and human review in its web interface. The sections below identify which operations you can run from the CLI.

## Use cases

| Use case | Typical users | What ADP can do |
| --- | --- | --- |
| Accounts payable | Accounts payable staff and shared services reviewers | Extract parties, amounts, quantities, and payment terms from payment requests, contracts, invoices, and receiving or acceptance records. Keep the source of each value for reconciliation. |
| Travel and expenses | Expense accountants, travel approvers, and reimbursement staff | Collect dates and amounts from transport, meal, and lodging receipts. Verify eligible invoices when reviewing a claim. |
| Financial statements | Credit risk analysts, supply chain finance reviewers, corporate finance teams, and industry researchers | Parse reports and tables, extract the company, reporting year, and requested figures, and retain a reference to each source. |
| International invoices and receipts | Cross-border finance and operations teams, multinational accounts payable teams, and international buyers | Convert invoices and receipts in different languages, currencies, and layouts into fields for payments and reimbursements. |
| Mainland China invoices and tickets | Finance staff, tax compliance teams, and shared services reviewers | Extract details from VAT invoices, train tickets, and airline itineraries, and verify supported invoices. |
| Purchase orders | Buyers, accounts payable teams, and supplier managers | Extract buyer and seller details, line items, quantities, prices, and delivery terms for ERP entry and matching against goods receipts and invoices. |
| Identity and qualification documents | HR, due diligence, business qualification, vehicle registration, and insurance teams | Identify documents such as ID cards, business licenses, passports, and vehicle certificates, and extract fields for onboarding or registration. |
| Full-text parsing and knowledge management | Contract archivists, report editors, and knowledge management teams | Convert contracts, reports, manuals, and papers into structured text and tables for storage, search, and analysis. |
| Custom forms and mixed document sets | Teams handling nonstandard forms, contracts, or multi-document checks | Define fields and categories for documents outside the preset apps. Classify a combined file and retain the original page numbers for each document. |

## Platform capabilities

- **Preset apps** provide field configurations for common invoices, orders, and certificates.
- **Multi-document review** brings together values from payment requests, contracts, invoices, and goods receipts while preserving their sources.
- **Custom apps** let teams choose extraction fields, types, prompts, output formats, and classification categories.
- **Source highlighting and review** help reviewers locate a field on the original page and investigate flagged results.
- **System integration** delivers structured data through APIs to ERP and office automation systems.
- **Agent workflows** let an assistant select an app, process files, and organize results from a natural-language request.

## Command overview

Run `adp` or `adp --help` to see the commands in your installation. This example shows the v2 CLI with the China region selected and English help enabled. The available commands depend on the version and region.

```text
Usage: adp [options] COMMAND ...

Laiye ADP document processing. Run adp skills show to read the business guide.

Commands:
  Document processing
    parse           Read full text, tables and layout from all or selected
                    pages.
    extract         Extract field values with an existing app or one-off
                    fields.
    classify        Identify document types with a classification app and
                    return each material's original pages and unclassified
                    pages.
    verify-invoice  Verify a domestic invoice in the China region.
  Applications and integration
    apps            Find apps, inspect settings, create extraction or
                    classification apps, and edit extraction settings.
    webhook         Manage Webhook subscriptions and delivery logs.
  Account and connection
    config          View effective settings, save the connection or check
                    connectivity. Omit the subcommand to show settings.
    credit          Read the credit balance for this account and region.
  Guides and CLI management
    skills          Find the bundled guide or read a topic with skills show.
    schema          Describe this version’s available commands and options as
                    JSON.
    help            Show command help, e.g. help parse query.
    version         Show the CLI version.
    update          Check for an update or install it explicitly.
    feedback        Submit a usage issue or a suggestion.

Output:
  --json            Write one JSON response to stdout.

Help:
  -h, --help        Show this help and exit.
  --version         Show the CLI version.
```

Use `adp <command> --help` for options, for example `adp parse --help` or `adp apps --help`.

## Quick start

### Repository layout

```text
adp-cli/
├── README.md          # Installation and usage in English
├── README_CN.md       # Installation and usage in Simplified Chinese
├── SKILL.md           # Agent instructions for using the CLI and its guide
├── LICENSE            # Commercial license
├── package.json       # npm package metadata and adp command entry point
├── bin/adp.cjs        # CLI launcher
├── adp_cli/           # CLI implementation
├── skills/adp-cli/    # Guide and references installed with the CLI
└── tests/             # CLI tests
```

An agent only needs the standalone `SKILL.md` and access to an installed CLI. It can run `adp skills` to locate commands, parameters, presets, and task guidance without a copy of this source tree in its skill directory.

### 1. Install the CLI

> **Version availability.** The npm `latest` release is `1.11.0`. This repository contains `2.0.0-beta.1`, which has not been published to npm. The v2 examples below use `adp skills`, `adp apps`, and options that are unavailable in the stable release. To use this skill with a registry installation, you need a published CLI version that includes those commands.

With Node.js and npm installed, run the following to install the stable package:

```sh
npm install -g @laiye-adp/agentic-doc-parse-and-extract-cli
adp version
adp --help
```

If you already use the v2 preview, use its built-in updater to keep a newer preview from being overwritten by an older stable release.

On v2, `adp skills` works without an API key. Its first output line gives the absolute path to the bundled guide. Open the `README.md` in that directory in the same environment where you run the CLI, then follow the references for your task.

### Check for updates in v2

```sh
adp update --check
adp update
adp version
```

`--check` reports available updates. Running `adp update` installs a newer release if one is available. The updater preserves your account settings, works without an API key, and skips downgrades.

- Stable versions check the `latest` channel. Beta versions check both `beta` and `latest` and select the newer version. For example, `2.0.0-beta.1` can upgrade to stable `2.0.0`. After that, it follows the stable channel.
- The updater supports global npm installations and repository checkouts linked as the active global CLI. Updating a linked checkout switches the global `adp` command to the published package and preserves the checkout.
- A checkout run directly must be registered as the active global CLI before the updater can replace that installation. Follow the installation instructions printed by the command.
- To request a specific published version, run `adp update --version VERSION`. The requested version must be at least as recent as the installed one.

### 2. Configure your account in v2

Get an API key for your account’s region. [China](https://adp.laiye.com/?utm_source=github&from=getkey) · [Global](https://adp-global.laiye.com/?utm_source=github&from=getkey)

Enter the key at the terminal prompt. The prompt hides your input.

```sh
adp config set
adp config --json
```

`adp config` and `adp config get` show the effective settings. JSON output uses `api_base_url` for the service URL. The CLI can reuse saved credentials. For automation, set `ADP_API_KEY` in the host’s secret store to override a saved key. Keep API keys out of chat, source control, and feedback submissions.

Save the region, service URL, tenant, and language with `adp config set`. For example, the first command below selects the China public cloud. The second configures a dedicated deployment.

```sh
adp config set --region cn --lang zh
adp config set --api-base-url https://adp.example.com --region cn --tenant laiye --lang zh
```

For the global public cloud, run `adp config set --region global --lang en`. You can change these settings using an existing key. When you omit the public cloud address, the CLI determines the region from the key independently of the conversation language. Automation can override saved values with `ADP_REGION`, `ADP_API_BASE_URL`, `ADP_TENANT_NAME`, and `ADP_LANG`. Business commands, `schema`, `help`, and `skills` read the configured values. Set the connection flags on `config set`.

To troubleshoot connectivity or authorization, run:

```sh
adp config check --json
```

This runs an online connection and authorization check without submitting a document. You can process files without running this check first.

### 3. Add the skill to your agent

Put [SKILL.md](SKILL.md) in a skill directory using your agent platform’s installation procedure. The host needs terminal access, local file access, and access to the installed CLI. Installing the npm package and registering the agent skill are separate steps. Terminal-only users can skip this step.

Give the assistant files and a concrete request, for example:

> Extract the number, date, and amount from each invoice. Put them in a table and include the source filename for each row.

The assistant uses `adp skills` to read the guide for its installed CLI, select commands, and organize the results.

### 4. Process documents with v2

Replace the example paths with files available to the machine or container running the CLI. Quote paths that contain spaces. The CLI uploads local files and also accepts accessible HTTP(S) URLs.

```sh
adp parse ./contract.pdf --json
adp extract ./invoice.pdf --app overseas-invoice --json
```

Use `local` for a local file or directory, or `url` for a URL or a UTF-8 list containing one URL per line. Use `--input-list -` to read a file list from standard input.

```sh
adp parse local ./contract.pdf --json
adp extract url ./invoice-urls.txt --app overseas-invoice --json
```

Use the command group that submitted the task to check its status. The commands are `adp parse query`, `adp extract query`, and `adp classify query`. Add `--watch` to keep polling. Each group also provides `cancel` for pending tasks that have yet to be picked up.

For one-off extraction, create a UTF-8 file named `fields.json`:

```json
[
  {"name": "Contract number"},
  {"name": "Contract amount", "prompt": "Return the total amount including tax"}
]
```

Then run:

```sh
adp extract ./contract.pdf --fields-file ./fields.json --json
```

One-off extraction accepts 1–20 uniquely named fields and returns results synchronously. For each extraction, supply an app or a list of fields.

Parsing uses Enhanced Parsing 2.0 (`fast_vlm`) by default. Source coordinates, header and footer removal, and stamp recognition are off by default. Enable them individually with `--highlight`, `--remove-header-footer`, and `--recognize-stamps`. A bare flag enables the option. You can also use an explicit value such as `--highlight=true` or `--highlight=false`.

Extraction inherits the app’s settings for translation, coordinates, confidence, and invoice verification unless you override them. Supported international invoice and receipt apps split multiple tickets by default. Use `--multi-ticket=false` to disable splitting for a request. Additional per-page recognition results are off by default. See the extraction guide for supported cases.

Synchronous requests have a default timeout of 300 seconds. For parsing and extraction, use `--timeout` to set a value from 1 to 900 seconds. Parsing, app-based extraction, and classification run synchronously by default. Use `--async` or `--no-wait` on commands that support asynchronous processing. Asynchronous polling and `query --watch` have a default wait of 900 seconds per task and allow longer values via `--timeout`.

Find an app by name or document type, then use its ID to inspect its fields. For recurring tasks, you can create a high-speed extraction app or a classification app. The bundled apps guide documents the configuration file formats.

```sh
adp apps list --type extract --source custom --name "Purchase contract" --json
adp apps get APP_ID --json
adp skills show apps
```

Submit a batch, save the task references, and use them later to check the results:

```sh
adp extract ./invoices --app overseas-invoice --no-wait --export ./tasks.json
adp extract query --file ./tasks.json --watch --json
```

To cancel a pending task, replace `TASK_ID` with the ID returned at submission:

```sh
adp parse cancel TASK_ID --json
```

Cancellation is available until the task has been picked up. If polling times out, use the saved reference to check again. If you are unsure whether a submission was accepted, check its status before resubmitting.

**Usage and concurrency.** Report the recorded credits returned by the service. The bill determines the final charge. If the service omits the amount, leave it unspecified. For multiple files, task queries, or cancellations, the CLI reads the account’s concurrency limit and caches it for 24 hours per key, service URL, and tenant. If a refresh fails, the CLI reuses a valid cached limit for the same connection, or falls back to one slot. It uses at most one slot per input, up to the shared account limit. A single input uses one slot without a quota lookup. Other clients can use the same account capacity. Queue capacity is tracked separately.

With `--async`, each slot submits one document, then waits for the task to finish or for polling to time out before taking another document. The timer starts when each submission succeeds. The default is 900 seconds per task, including for `query --watch`. With `--no-wait`, the limit applies to simultaneous submissions. The CLI can submit the entire batch while earlier tasks are still running. If polling times out or a query fails, the remote task may continue. Keep the original reference to check again.

Command help groups options by purpose. Use `adp parse --help` for parsing options and `adp config set --help` for connection and language settings. The `--json` flag controls output for the current invocation.

For more commands and regional preset keys, run `adp skills`. Use `adp skills show extract` for extraction guidance or `adp schema` for the commands, options, and examples available in your configured region.

### Installation troubleshooting

| Symptom | What to do |
| --- | --- |
| The terminal cannot find `adp` | Reopen the terminal and ensure npm’s global command directory is on `PATH`. Run `npm prefix -g` to find the prefix. On Windows, commands usually live in that directory. On macOS and Linux, check its `bin` subdirectory. |
| PowerShell blocks script execution | Use `npm.cmd` in place of `npm` and `adp.cmd` in place of `adp`. |
| The CLI reports `PYTHON_UNAVAILABLE` | Install Python 3.10 or later and add it to `PATH`, or set `ADP_PYTHON` to the full executable path without arguments. |
| The CLI does not recognize `skills` or `apps` | Check `adp version` and `adp --help`, then check the release note above. A compatible CLI release is required for these commands. |
| The stable npm package reports an unsupported system or a missing executable | The stable release supports Windows, macOS, and Linux on x64 and arm64. Enable npm optional dependencies when installing. |

## Support and contact

- [ADP public cloud user manual](https://laiye-tech.feishu.cn/wiki/UDYIwG42pisBbFkJI39ctpeKnWh)
- [Open API integration guide](https://laiye-tech.feishu.cn/wiki/PO9Jw4cH3iV2ThkMPW2c539pnkc)
- [Contact the product team](mailto:global_product@laiye.com)
- [Laiye website](https://laiye.com/)
- [ADP China](https://adp.laiye.com/?utm_source=github) · [ADP Global](https://adp-global.laiye.com/?utm_source=github)

<p align="center">© 2026 Laiye. All rights reserved.</p>
