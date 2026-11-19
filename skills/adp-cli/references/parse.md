# Parse and classify documents

Use parsing for the full text, layout, and page-level information. Use extraction when the user wants named fields.

```sh
adp parse ./report.pdf --json
adp parse ./report.pdf --mode agentic_v2 --pages 1,3-5 --json
```

| Mode | When to use |
| --- | --- |
| `standard` | Default for readable digital documents and general use. |
| `advance` | Enhanced parsing for complex layouts with stamps, signatures, or multiple tables. |
| `agentic_v2` | Complex layouts or documents with structured tables and formulas. |
| `thai_ocr` | Primarily Thai-language documents. Source locations and header/footer removal are unavailable in this mode. |

Page numbers start at 1 and refer to the original document. For a mixed bundle or an uncertain document type, classification returns the document types and original page ranges. Use an existing classification application ID. For known types, go directly to the matching extraction preset.

`adp classify` requires `--app`; a natural-language list of categories is not a classification application. If the user needs a new classification scheme, first agree on the category names and boundaries, then obtain an existing configured application ID before running it. The command does not create or configure an application.

```sh
adp classify ./mixed-documents.pdf --app CLASSIFICATION_APP_ID --json
```
