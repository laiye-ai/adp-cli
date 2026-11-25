"""Command-line contracts for document operations."""

import argparse

from .catalog import RECOGNIZE_MODES
from .boolean_flags import add_boolean_option


def register(add, document_input, region, lang="zh"):
    def text(zh, en):
        return en if lang.lower().startswith("en") else zh

    def toggle(parser, flag, dest, zh, en, *, default=None, request_default=None):
        if request_default is not None:
            default_text = text("默认开启" if request_default else "默认关闭",
                               "On by default" if request_default else "Off by default")
        else:
            default_text = text("省略时沿用应用配置" if default is None else "默认关闭",
                               "Omit to inherit the app setting" if default is None else "Off by default")
        setting = text(
            f"{default_text}；传 {flag} 开启，{flag}=false 关闭。",
            f"{default_text}; use {flag} to enable or {flag}=false to disable.")
        help_text = text(zh, en)
        if help_text != argparse.SUPPRESS:
            help_text += " " + setting
        add_boolean_option(parser, flag, dest=dest, default=default, help=help_text)

    def command(name, zh, en, examples):
        parser = add(name, text(zh, en))
        document_input(parser, lang)
        parser.formatter_class = argparse.RawDescriptionHelpFormatter
        parser.epilog = text("示例", "Examples") + "\n  " + "\n  ".join(examples)
        if name in {"parse", "extract", "classify"}:
            parser._option_string_actions["--file-name"].help = text(
                "可选文件名。使用 Base64 或无法从下载地址判断文件名时，建议提供含扩展名的名称。"
                if name != "extract" else
                "按 --app 抽取时可选，建议包含扩展名。一次性字段抽取请省略。",
                "Optional filename including an extension for Base64 content or URLs without an inferable filename."
                if name != "extract" else
                "Optional filename including an extension for app extraction. Omit for one-off fields.")
        return parser

    parse = command("parse",
                    "将每份文档的全文或指定原始页解析为正文、表格和版面结构，供阅读、翻译或构建知识库。"
                    "默认使用增强解析 2.0（fast_vlm），可切换解析模式、去除页眉页脚和页码，或识别并提取印章。"
                    "默认关闭正文和表格的来源坐标，需要时传 --highlight 开启。"
                    "开启去除页眉页脚且未指定模式时，使用智能解析 2.0（agentic_v2）。"
                    "用户说“OCR”且只要金额、证件号等字段值时，使用 adp extract。默认同步解析并返回结果。"
                    "需要后台处理时传 --no-wait，随后用原任务 ID 或导出清单执行 adp parse query。",
                    "Parse the full document or selected original pages into text, tables and layout for reading, translation or a knowledge base. "
                    "The default is enhanced parsing 2.0 (fast_vlm). Select another parsing mode, remove headers, footers and page numbers, "
                    "or recognize and extract stamps. Source coordinates for text and tables are off by default; enable them with --highlight. "
                    "Enabling header/footer removal without --mode selects intelligent parsing 2.0 (agentic_v2). "
                    "When a user says OCR but wants values such as amounts or ID numbers, use adp extract. Parsing is synchronous by default. "
                    "For background processing use --no-wait, then run adp parse query with the original task ID or exported manifest.",
                    ("adp parse report.pdf --pages 1,3-5", "adp parse scans.pdf --mode fast_vlm --no-wait"))
    parse.add_argument("--mode", choices=RECOGNIZE_MODES, help=text(
        "默认 fast_vlm（增强解析 2.0），适合扫描件、复杂版式和多表格；agentic 适合插图和混合版式；"
        "agentic_v2 适合复杂表格和公式；thai_ocr 适合以泰语为主的文档。开启去页眉页脚且未指定模式时选 agentic_v2。",
        "Default fast_vlm for scans, complex layouts and multiple tables. Use agentic for mixed layouts and illustrations, "
        "agentic_v2 for complex tables and formulas, or thai_ocr for Thai. Header/footer removal without --mode selects agentic_v2."))
    page_help = text("原始页码从 1 开始，例如 1,3-5；省略时处理全部页面。",
                     "Original page numbers starting at 1, e.g. 1,3-5. Omit to process all pages.")
    parse.add_argument("--pages", help=page_help)
    parse.add_argument("--app-id", dest="app", help=argparse.SUPPRESS)
    toggle(parse, "--remove-header-footer", "remove_header_footer",
           "去除页眉、页脚和页码。支持 agentic、agentic_v2；开启且未指定模式时使用 agentic_v2。",
           "Remove headers, footers and page numbers. Supports agentic and agentic_v2. Enabling this without --mode selects agentic_v2.",
           default=False)
    toggle(parse, "--highlight", "enable_highlight",
           "返回正文和表格的来源坐标，可能略微增加耗时。支持 agentic、fast_vlm、agentic_v2。",
           "Return source coordinates for text and tables, which may add processing time. Supports agentic, fast_vlm and agentic_v2.",
           default=False)
    toggle(parse, "--recognize-stamps", "enable_stamp_recognition",
           "在支持的文档类型且已开通印章能力时，返回印章文字和位置，生成裁图时附图像地址。",
           "For supported documents and deployments, return stamp text and positions, plus image URLs when stamp crops are produced.",
           default=False)

    extract = command("extract",
                      "从每份文档提取字段值，例如身份证上的姓名、合同中的付款期限。根据用户是否指定抽取应用、字段或文档类型选择用法。\n\n"
                      "指定了抽取应用。已知应用 ID 时，通过 --app 直接运行。用户点名团队应用时，用 adp apps list --type extract "
                      "--source custom --name 名称查找。来源不明确时查询两种来源，同名结果无法区分时请用户选择。"
                      "用户同时点名字段时，按应用规则抽取，再展示所需字段。\n\n"
                      "一次性抽取。用户明确本次所需字段且没指定应用时，使用 --fields 或 --fields-file 提供 1–20 个字段，同步返回结果。\n\n"
                      "只给文档类型。用 adp apps list --type extract --source preset --document-type 文种查找预置应用，"
                      "再按返回的 ID 抽取。没有匹配预置时，根据文档和用途确定本次字段，仍不明确时询问用户。\n\n"
                      "专业抽取（自定义抽取应用）。用户对准确率、处理速度、跨版式一致性有明确要求，或需要长期复用规则时，"
                      "可推荐创建自定义抽取应用。用户决定创建后，用 adp apps create --type extract 保存字段类型、取值规则和输出格式，"
                      "并在代表性样本上验证效果和耗时。\n\n"
                      "按应用抽取默认同步。需要后台处理时使用 --no-wait，随后执行 adp extract query。一次性字段抽取仅支持同步。"
                      "按实际返回字段作答，缺失字段如实说明。需要整页原文、Markdown 或版面结构时使用 adp parse。",
                      "Extract field values from each document, such as a name on an ID or payment terms in a contract. "
                      "Choose the input according to the application, fields or document type the user supplied.\n\n"
                      "Specified application. Run a known ID with --app. Find a named team app with adp apps list --type extract "
                      "--source custom --name NAME. Search both sources when the source is unknown and ask the user to distinguish identical names. "
                      "When the user also names fields, run the application's rules and display those fields.\n\n"
                      "One-off extraction. When the user specifies fields without choosing an app, supply 1–20 fields using --fields or --fields-file "
                      "and return their values synchronously.\n\n"
                      "Document type only. Use adp apps list --type extract --source preset --document-type TYPE to find a preset, then run its ID. "
                      "If none matches, choose fields from the document and business purpose, or ask the user when the goal remains unclear.\n\n"
                      "Professional extraction (custom extraction app). Recommend a custom app for explicit accuracy, speed, cross-layout consistency "
                      "or reuse requirements. Once the user chooses to create it, save field types, rules and formatting with adp apps create --type extract "
                      "and validate accuracy and processing time on representative samples.\n\n"
                      "App extraction is synchronous by default. Use --no-wait for background work and adp extract query to retrieve it. "
                      "One-off fields support synchronous extraction. Report the fields actually returned and identify missing values. "
                      "Use adp parse for full original text, Markdown or layout.",
                      ("adp extract receipt.pdf --app overseas-invoice", "adp extract contract.pdf --fields-file fields.json"))
    selectors = extract.add_mutually_exclusive_group()
    selectors.add_argument("--app", help=text("预置抽取应用别名或已有抽取应用 ID。可用 apps list --type extract 查找。",
                                               "Preset alias or existing extraction app ID. Discover apps with apps list --type extract."))
    selectors.add_argument("--app-id", dest="app", help=argparse.SUPPRESS)
    fields_help = text("本次同步抽取 1–20 个字段，按期望顺序填写，每项含非空 name 和可选 prompt，名称去除首尾空格后忽略大小写须唯一。"
                       "与 --app 二选一，此模式请省略选页及所有应用配置开关。",
                       "Define 1–20 fields in output order for synchronous one-off extraction. Each needs a name and optional prompt. "
                       "Trimmed names are case-insensitively unique. Choose fields or --app. Omit page selection and app configuration switches.")
    selectors.add_argument("--fields", metavar="JSON", help=fields_help)
    selectors.add_argument("--fields-file", metavar="FILE", help=text("从 UTF-8 JSON 数组读取，可用 - 读取标准输入。", "Read a UTF-8 JSON array. Use - for stdin. ") + fields_help)
    extract.add_argument("--parse-task-id", help=text(
        "标准版自定义抽取可复用同账号、同区域、同租户成功的异步解析；填 32 位十六进制任务 ID。省略文件输入；如传 --pages，须与原解析页范围完全一致。不适用于 Markdown 或 Excel。",
        "For a standard custom extraction app, reuse a successful asynchronous parse from the same region, tenant and account. "
        "Supply its 32-digit hex task ID and omit file inputs. Any --pages selection must exactly match the original parsed pages. Excludes Markdown and Excel."))
    extract.add_argument("--pages", help=page_help + " " + text(
        "仅按应用抽取；卡证一次最多 5 页，国内通用票据按整份处理，原生 Markdown 仅第 1 页。",
        "App extraction only. Card/ID presets allow up to 5 pages, domestic general bills process the entire file, and native Markdown has only page 1."))
    toggle(extract, "--multi-ticket", "enable_multi_ticket",
           "适用于海外票据国际通用高速版和东南亚版的预置别名或已有应用 ID，将同一文件中的多张票据拆分。",
           "Split multiple tickets within one file for international high-speed and Southeast Asian invoice apps. Use a preset alias or an existing app ID.",
           request_default=True)
    toggle(extract, "--translate-field-values", "enable_field_value_translation",
           "经典/高速自定义抽取、海外票据、采购订单和送货单可将字段值译为已配置的请求语言。用 config set --lang 设置。",
           "Translate field values into the configured request language for classic/high-speed custom apps, overseas invoices, purchase orders and delivery notes. Set it with config set --lang.")
    fast_apps = text("适用于高速自定义、国际通用高速版和东南亚版海外票据、送货单。高速自定义启用跨页增强时须关闭。",
                     "For high-speed custom apps, global high-speed and Southeast Asian invoices, and delivery notes. Disable when custom cross-page enhancement is enabled.")
    toggle(extract, "--highlight", "enable_highlight",
           "返回字段在原文的位置。" + fast_apps,
           "Return source positions of field values. " + fast_apps)
    toggle(extract, "--confidence", "enable_confidence",
           "返回字段置信度。" + fast_apps,
           "Return field confidence scores. " + fast_apps)
    toggle(extract, "--with-recognition-result", "with_rec_result",
           "经典自定义抽取、采购订单和海外票据标准版可附带逐页解析结果。仅要全文时用 parse。",
           "Include per-page recognition alongside fields for classic custom apps, purchase orders and standard overseas invoices. For full text alone use parse.",
           request_default=False)
    toggle(extract, "--verify-invoice", "verify_invoice",
           "仅中国区国内通用票据。可提供 domestic-bills 或同类型的已有应用 ID，对本次抽取进行查验。",
           "For China domestic general bills. Use domestic-bills or an existing app ID of that type to verify this extraction.")
    if region != "cn":
        extract._option_string_actions["--verify-invoice"].help = argparse.SUPPRESS

    classify = command("classify",
                       "判断文件的文档类型（如发票、合同），或找出混合文件中每份材料所在的原始页面。\n\n"
                       "选择分类应用。使用当前账号创建、且包含所需类别的分类应用。用 adp apps list --type classify 查找，"
                       "没有合适的应用时，用 adp apps create --type classify 传入名称和类别配置创建，再使用返回的 app_id。\n\n"
                       "提交文件。通过 --app 提供分类应用 ID，传入 PDF、JPEG 或 PNG。每份输入独立分类，按文件汇总。"
                       "省略 --pages 时分类整份文件；传 --pages 2,4 时只分类原文件第 2、4 页，结果保留原始页码。\n\n"
                       "解读结果。files[].data.segments 按材料列出文种和原始页码，files[].data.unclassified_pages 列出未分类页。"
                       "判断整份文件的单一文种时，应分类全部页面；仅当所有页面均归入同一类别时报告该类别。"
                       "若命中多个类别或有未分类页，列明相应页码，并将整份文件的文种标为待确认。\n\n"
                       "默认同步分类并返回结果。需要后台处理时传 --no-wait，随后用原 task_ref 或任务 ID 执行 adp classify query。"
                       "仅需抽取已知文种的字段值时，使用 adp extract。",
                       "Identify a file's document type, such as an invoice or contract, or locate each material's original pages in a mixed file.\n\n"
                       "Choose a classification app. Use an app created by the current account with the required categories. "
                       "Find it with adp apps list --type classify. If none fits, use adp apps create --type classify with a name "
                       "and category definitions, then use the returned app_id.\n\n"
                       "Submit files. Supply the classification app ID with --app and PDF, JPEG or PNG inputs. "
                       "Each input is classified independently and results are grouped by file. Omit --pages to classify the whole file; "
                       "--pages 2,4 classifies only original pages 2 and 4, retaining their original page numbers.\n\n"
                       "Interpret results. files[].data.segments lists each material's document type and original pages; "
                       "files[].data.unclassified_pages lists unclassified pages. To identify one type for the whole file, classify all pages. "
                       "Report a single type only when every page belongs to the same category. If multiple categories or unclassified pages "
                       "remain, list their pages and mark the whole file's document type as requiring confirmation.\n\n"
                       "Classification is synchronous by default. Use --no-wait for background processing, then run adp classify query "
                       "with the original task_ref or task ID. Use adp extract when only field values from a known document type are needed.",
                       ("adp classify document.pdf --app CLASSIFIER_ID", "adp classify packet.pdf --app CLASSIFIER_ID --pages 3,5",
                        "adp classify packet.pdf --app CLASSIFIER_ID --no-wait"))
    classify.add_argument("--app", required=True, help=text(
        "当前账号创建的分类应用 ID，决定识别哪些文种。用 apps list --type classify 查找，或用 apps create --type classify 创建。",
        "Classification app ID created by the current account, defining the document types to recognize. Find it with apps list --type classify or create one with apps create --type classify."))
    classify.add_argument("--pages", help=text(
        "只分类指定的原始页码，从 1 开始，例如 1,3-5；省略时分类全部页面，结果保留原始页码。判断整份文件的文种时请省略。",
        "Classify only these original pages, starting at 1, e.g. 1,3-5. Omit for all pages. Results retain original page numbers. Omit when identifying the whole file's document type."))
