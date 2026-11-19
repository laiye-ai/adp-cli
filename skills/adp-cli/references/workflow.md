# Official ADP workflows

Supply all files for the same case to a single `adp workflow` command. Start a separate invocation for a separate business case. In Global, the account must already have the corresponding published workflow application.

| Template key | Inputs and result |
| --- | --- |
| `financial_report_extraction` | A financial report. Extracts report information, income statements, balance sheets, and cash-flow tables. |
| `finance_payable` | Materials for one accounts payable case, such as a payment application, contract, invoice, order, or acceptance record. Returns the workflow's accounts payable result. |
| `expense_reimbursement` | Materials for one reimbursement, such as an application, receipts, and travel records. Returns review results for the submitted expenses. |

Treat the business case as the unit of submission. A directory can contain several unrelated cases; separate them before invoking the command. For financial reports, keep the company, reporting period, and report identity clear. For payable or reimbursement cases, retain the association between the main application and its supporting materials.

Use the template that matches the requested business outcome. A request to extract invoice amounts alone does not require a review workflow. An ambiguous request such as "check the risks" needs a clear review objective. Do not invent approval limits or company policy, or present your own assessment as a verdict returned by the workflow. This command runs the three listed templates; it does not create or modify workflows or accept arbitrary policy fields.

```sh
adp workflow financial_report_extraction ./annual-report.pdf --json
adp workflow finance_payable ./invoice.pdf ./purchase-order.pdf --json
adp workflow expense_reimbursement ./claim.pdf ./receipts.pdf --json
```

A synchronous workflow returns a `run_id`, which the CLI can use to look up recorded credits. Use `adp task --run-id RUN_ID --watch --json` to follow an existing run. For asynchronous submission and interpreting usage, see [Tasks and usage](tasks.md).
