# Find and manage document applications

Use the application catalog for the connected account, tenant and region. Each entry reports an `app_id`, `app_name`, `source` and `engine_type`. For example, when a user asks to extract an invoice, search for the matching preset. When the user names a team application, search by name and inspect its saved fields before using it.

```sh
adp apps list --type extract --source preset --document-type invoice --json
adp apps list --type extract --source custom --name "Purchase contract" --json
adp apps list --type classify --json
adp apps get APP_ID --json
adp apps get APP_ID --config-version VERSION --json
```

List returns `data.list` and `data.range` with the page offset, size and total. Start with the default 20 entries. To read the next page, increase `--offset` by the number of entries returned. `--with-output-schema` includes available output definitions. Extraction definitions here come from a published configuration when available. Use `apps get` for the app name and description, saved extraction fields and their types, prompts and formats, configuration version, and parsing mode. The parsing mode is empty for high-speed custom extraction apps. On `get`, use `--config-version` only to select a saved version of a custom extraction app; omitting it returns the latest saved configuration. Do not pass it for preset apps or other app types.

## Save reusable extraction rules

Use a custom extraction app for repeated document types or when accuracy, processing speed or consistency across layouts matters. Agree on field types, extraction rules and output formats. Evaluate the initial configuration against representative files before adopting it for repeated extraction.

For extraction, `apps create` creates a high-speed custom extraction app. These apps do not support `extract --parse-task-id`; reusing a successful asynchronous parse requires an existing standard custom extraction app.

A file such as `contract-fields.json` can hold a complete JSON array of field definitions or an object containing that array as `extract_fields`.

```json
[
  {"field_key": "supplier", "field_name": "Supplier", "field_type": "string"},
  {"field_key": "total", "field_name": "Contract total", "field_type": "number",
   "field_prompt": "Return the final amount including tax.",
   "format": {"mode": "preset", "preset": "decimal", "decimal_places": 2}}
]
```

```sh
adp apps create --name "Purchase contract" --config contract-fields.json --json
adp extract ./contract.pdf --app APP_ID --json
```

`apps create` defaults to `--type extract`; pass `--type classify` when creating a classification app. Read the new `data.app_id` and `data.config_version` from the create response. Each top-level field requires `field_key`, `field_name` and `field_type` (`string`, `number`, `date` or `table`). For a table, put its columns in `sub_fields`. A column requires a key and name, and defaults to `string`. Keys must be unique across fields and columns. Use `field_prompt` for extraction instructions and `format` on number or date fields to specify their output formats. To set app-wide options on creation, wrap the array in `{"extract_fields":[...]}` and add applicable properties: `app_code`, `app_label`, `enable_highlight`, `enable_field_value_translation` or `enable_confidence`. These properties belong in the `--config` JSON object; they are not separate CLI flags.

## Update or delete a custom extraction app

A metadata-only update changes the supplied name or description. To edit fields, start from the fields returned by `apps get`, keep the keys and definitions you intend to retain, and submit the entire array through `--config`. An update also accepts an object containing only `extract_fields`; creation-only app properties are not accepted in this object. This saves a new version. On `update`, pass `--config-version` only together with `--config` to select the configuration to use as the base. Do not pass it for a name-only or description-only update. Published versions have a separate lifecycle in ADP.

```sh
adp apps update APP_ID --name "Purchase contract v2" --json
adp apps update APP_ID --config contract-fields.json --config-version VERSION --json
adp apps delete APP_ID --json
```

Deletion removes the selected custom extraction app, its configurations and its associated extraction data. Use the ID of the specific app the user asked to remove. The service verifies edit access for both updates and deletions. If a create request has an uncertain receipt, look up the submitted name with `apps list --source custom` before submitting a second create.

## Create a classification app

Define 1–10 categories as an array in `categories.json`. Use a stable, unique `category_key` and a descriptive `type_name` for each category. Optional descriptions help distinguish similar materials.

```json
[
  {"category_key": "invoice", "type_name": "Invoice", "description": "A supplier's bill for payment"},
  {"category_key": "order", "type_name": "Purchase order", "description": "A buyer's order authorizing a purchase"}
]
```

```sh
adp apps create --type classify --name "Payables packet" --config categories.json --json
adp classify ./packet.pdf --app CLASSIFICATION_APP_ID --json
```
