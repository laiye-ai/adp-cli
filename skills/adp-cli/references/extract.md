# Extract structured fields

Choose a document preset for a known type. Use `--app <APP_ID>` when the user has supplied an existing extraction application. Use explicit fields for a custom target schema, or pass the file alone when the fields should be inferred from it. Supply at most one of `--app`, `--fields`, and `--fields-file`.

Use the user's requested field meanings, including any line-item detail, to select the extraction path. Ask about an unclear field meaning or required value format when necessary; do not ask the user to design an application just to provide a custom field list. Automatic field selection is for requests without an explicit target schema.

```sh
adp extract ./invoice.pdf --app overseas-invoice --json
adp extract ./invoice-cn.pdf --app domestic-bills --json
adp extract ./agreement.pdf --json
adp extract ./agreement.pdf --fields-file ./fields.json --json
```

With automatic field selection, the CLI uses up to 20 distinct recommended fields per file and reuses that file for extraction. Read `files[].fields_used` for the selected fields and `files[].data.extraction_result` for their values.

For explicit fields, prepare a JSON array with 1–20 unique `name` values and an optional `prompt` for each. The CLI uses the same list for each file in the request. Automatic and explicit field extraction return synchronously. Use the flag for a short list in shells that support single-quoted arguments such as Bash, Zsh, and PowerShell 7.3 or later. The file form is useful for portability and larger lists.

```sh
adp extract ./agreement.pdf --fields '[{"name":"Contract number"},{"name":"Total amount","prompt":"Return the total including tax"}]' --json
```

App-based extraction skips human review. Use `--parse-task-id` with `--app` only to reuse the result of a successful parsing task with an eligible standard custom extraction app.

## Presets for China and Global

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
