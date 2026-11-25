"""Account-scoped document application discovery and management."""

import re

from .client import ApiError
from .operations import _data, _read_json


CATALOG = "/v1/app-catalog"
FIELD_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{0,63}")
CATEGORY_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
CREATE_OPTIONS = {"app_code", "app_label", "enable_highlight", "enable_field_value_translation", "enable_confidence"}


def register(add, common, lang="zh"):
    def t(zh, en):
        return en if str(lang).lower().startswith("en") else zh

    group = add("apps", t("查找文档应用，管理自定义抽取配置。", "Find document apps and manage custom extraction configurations."))
    actions = group.add_subparsers(dest="apps_action", metavar="ACTION", required=True)

    def action(name, zh, en, example):
        description = t(zh, en)
        parser = actions.add_parser(name, parents=[common], description=description, help=description,
                                    allow_abbrev=False, epilog=t("示例", "Example") + " • " + example)
        parser.add_argument("--export", metavar="FILE", help=t("将 JSON 回执写入文件。", "Write the JSON response to a file."))
        return parser

    def app_id(parser):
        parser.add_argument("app_id", metavar="APP_ID",
                            help=t("apps list 或 apps create 返回的应用 ID。", "Application ID returned by apps list or apps create."))

    def version(parser, *, updating=False):
        parser.add_argument("--config-version", metavar="VERSION",
                            help=t("仅与 --config 一起使用，指定修改抽取字段时的参考配置版本。",
                                   "Use only with --config to select the reference version for extraction field updates.") if updating else
                                 t("指定自定义抽取应用的配置版本；省略读取最新保存配置。预置或其他类型应用请省略。",
                                   "Select a custom extraction app configuration version. Omit for the latest saved configuration, or when reading presets or other app types."))

    listing = action("list", "分页查询可访问的抽取、解析和分类应用。", "List accessible extraction, parsing and classification apps.",
                     "adp apps list --type extract --source preset --document-type invoice --json")
    listing.add_argument("--type", choices=("extract", "parse", "classify"),
                         help=t("按业务类型筛选。省略时列出三类。", "Filter by business type. Omit to include all three types."))
    listing.add_argument("--source", choices=("all", "preset", "custom"), default="all",
                         help=t("平台预置或自定义应用。默认包含两者。", "Select preset or custom apps. The default includes both."))
    listing.add_argument("--name", help=t("按应用名称查找。", "Filter by application name."))
    listing.add_argument("--document-type", help=t("按抽取文种查找，例如身份证或发票。", "Find extraction apps for a document type, e.g. invoice."))
    listing.add_argument("--with-output-schema", action="store_true",
                         help=t("附带可用的输出字段定义。", "Include available output field definitions."))
    listing.add_argument("--offset", type=int, default=0, help=t("跳过的条数，从 0 开始。", "Number of entries to skip, starting at 0."))
    listing.add_argument("--limit", type=int, default=20, help=t("每页 1 至 1000 条，默认 20 条。", "Page size, 1–1000. Defaults to 20."))
    detail = action("get", "确认应用详细配置，读取名称、描述、抽取字段、字段类型、取值提示词、配置版本和解析模式等。",
                    "Inspect application details including its name, description, extraction fields, field types, prompts, configuration version and parsing mode.",
                    "adp apps get APP_ID --json")
    app_id(detail)
    version(detail)

    create = action("create", "保存可复用的自定义高速抽取或分类应用。", "Create a reusable custom high-speed extraction or classification app.",
                    'adp apps create --name "Invoice" --config fields.json --json')
    create.add_argument("--type", default="extract", choices=("extract", "classify"),
                        help=t("默认 extract，使用抽取字段定义；创建分类应用时选 classify，使用分类类别。", "Defaults to extract with extraction fields. Select classify with category definitions to create a classification app."))
    create.add_argument("--name", required=True, help=t("应用名称，1 至 50 个字符。", "Application name, 1–50 characters."))
    create.add_argument("--description", help=t("业务描述，最多 1500 个字符。", "Business description, up to 1500 characters."))
    create.add_argument("--config", required=True, metavar="FILE",
                        help=t("UTF-8 JSON 字段/类别数组，或含 extract_fields / classify_types 的对象。抽取字段支持类型、提示词、表格 sub_fields 和数值/日期 format；创建对象可附带应用级配置。用 - 读取标准输入，详见 adp skills show apps。",
                               "UTF-8 JSON array of fields/categories, or an object with extract_fields/classify_types. Extraction fields support types, prompts, table sub_fields and numeric/date format. Creation objects can include app-wide settings. Use - for stdin; see adp skills show apps."))
    create.add_argument("--timeout", type=int, default=300, metavar="SECONDS",
                        help=t("创建请求超时，1 至 900 秒，默认 300 秒。", "Creation request timeout, 1–900 seconds. Defaults to 300."))

    update = action("update", "修改有权管理的自定义抽取应用。可单独修改名称或说明；修改字段前用 apps get 取得完整字段，保留原有字段后提交。", "Update an editable custom extraction app. Change its name or description independently; for field updates, read the full configuration with apps get and submit the fields to retain.",
                    'adp apps update APP_ID --config fields.json --config-version VERSION --json')
    app_id(update)
    version(update, updating=True)
    update.add_argument("--name", help=t("修改应用名称，省略则保留。", "Change the application name. Omit to retain it."))
    update.add_argument("--description", help=t("修改描述。空字符串清除描述。", "Change the description. An empty string clears it."))
    update.add_argument("--config", metavar="FILE",
                        help=t("完整字段 JSON 数组或仅含 extract_fields 的对象；保留原字段和表格列的 key、提示词及格式。用 - 读取标准输入，详见 adp skills show apps。",
                               "Complete field JSON array or an object containing only extract_fields. Preserve field and column keys, prompts and formatting. Use - for stdin; see adp skills show apps."))
    delete = action("delete", "按 ID 删除可管理的自定义抽取应用、配置及关联的抽取数据。", "Delete an editable custom extraction app, its configurations and its associated extraction data by ID.",
                    "adp apps delete APP_ID --json")
    app_id(delete)


class _ParameterError(ValueError):
    def __init__(self, path, zh, en):
        super().__init__(f"{path}: {en}")
        self.zh = f"{path}：{zh}"


def _invalid(path, zh, en):
    raise _ParameterError(path, zh, en)


def _text(value, path, maximum):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        _invalid(path, f"请填写 1 至 {maximum} 个非空白字符",
                 f"expected 1–{maximum} nonblank characters")
    return value.strip()


def _only_keys(value, allowed, path):
    if not isinstance(value, dict):
        _invalid(path, "请提供 JSON 对象",
                 "expected a JSON object")
    unknown = sorted(set(value) - allowed)
    if unknown:
        _invalid(f"{path}.{unknown[0]}", "不支持此属性，可选 " + ", ".join(sorted(allowed)),
                 "unknown property. Allowed: " + ", ".join(sorted(allowed)))


def _field_format(value, kind, path):
    if value is None:
        return
    if kind not in ("number", "date") or not isinstance(value, dict):
        _invalid(path, "仅数值或日期字段可设置格式对象",
                 "use a format object only on a number or date field")
    mode = value.get("mode")
    if mode == "custom":
        _only_keys(value, {"mode", "instruction"}, path)
        if not isinstance(value.get("instruction"), str) or not value["instruction"].strip():
            _invalid(path + ".instruction", "请说明需要的自定义格式",
                     "provide the desired custom format")
        return
    if mode != "preset":
        _invalid(path + ".mode", "请选择 preset 或 custom",
                 "choose preset or custom")
    if kind == "date":
        presets = ("date_iso", "date_slash", "date_cn", "datetime")
        _only_keys(value, {"mode", "preset"}, path)
    else:
        presets = ("integer", "decimal", "grouped_integer", "grouped_decimal")
        _only_keys(value, {"mode", "preset", "rounding", "decimal_places"}, path)
        if value.get("rounding", "half_up") not in ("half_up", "truncate"):
            _invalid(path + ".rounding", "请选择 half_up 或 truncate",
                     "choose half_up or truncate")
        if "decimal_places" in value and (value.get("preset") not in ("decimal", "grouped_decimal")
                                           or type(value["decimal_places"]) is not int or value["decimal_places"] < 0):
            _invalid(path + ".decimal_places", "仅小数预置格式可以填写非负整数位数",
                     "use a nonnegative integer on a decimal preset")
    if value.get("preset") not in presets:
        _invalid(path + ".preset", "请选择 " + ", ".join(presets),
                 "choose " + ", ".join(presets))


def _fields(items, create):
    if not isinstance(items, list) or not 1 <= len(items) <= 110:
        _invalid("extract_fields", "请提供包含 1 至 110 个字段的数组",
                 "expected an array with 1–110 fields")
    seen = set()

    def field(item, path, *, column=False):
        allowed = {"field_key", "field_name", "field_type", "field_prompt", "format"}
        _only_keys(item, allowed if column else allowed | {"sub_fields"}, path)
        _text(item.get("field_name"), path + ".field_name", 50)
        kind = item.get("field_type", "string" if column else None)
        if kind not in (("string", "number", "date") if column else ("string", "number", "date", "table")):
            _invalid(path + ".field_type", "请选择 string、number、date" + ("" if column else " 或 table"),
                     "expected string, number, date" + ("" if column else " or table"))
        key = item.get("field_key")
        if create or key is not None:
            if not isinstance(key, str) or (create and not FIELD_KEY.fullmatch(key)):
                _invalid(path + ".field_key", "请使用 1 至 64 个字母、数字或下划线，并以字母或数字开头",
                         "use 1–64 letters, digits or underscores, starting with a letter or digit")
            if create and key.lower() in seen:
                _invalid(path + ".field_key", "字段或列的 key 重复：" + key,
                         "duplicate field or column key: " + key)
            seen.add(key.lower())
        prompt = item.get("field_prompt")
        if prompt is not None and (not isinstance(prompt, str) or len(prompt) > 3000):
            _invalid(path + ".field_prompt", "最多 3000 个字符",
                     "expected at most 3000 characters")
        if kind == "table":
            columns = item.get("sub_fields")
            if not isinstance(columns, list) or not 1 <= len(columns) <= 30:
                _invalid(path + ".sub_fields", "表格须包含 1 至 30 列",
                         "expected 1–30 columns")
            if prompt:
                _invalid(path + ".field_prompt", "请将抽取提示词写在对应表格列上",
                         "set extraction prompts on individual columns")
            for index, child in enumerate(columns):
                field(child, f"{path}.sub_fields[{index}]", column=True)
        elif item.get("sub_fields") is not None:
            _invalid(path + ".sub_fields", "仅表格字段支持传入列定义",
                     "only table fields accept columns")
        _field_format(item.get("format"), kind, path + ".format")

    for index, item in enumerate(items):
        field(item, f"extract_fields[{index}]")
    tables = sum(item["field_type"] == "table" for item in items)
    if tables > 10 or len(items) - tables > 100:
        _invalid("extract_fields", "最多 10 个表格字段和 100 个普通字段",
                 "expected at most 10 tables and 100 scalar fields")


def _categories(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 10:
        _invalid("classify_types", "请提供 1 至 10 个分类类别",
                 "expected 1–10 categories")
    keys, names = set(), set()
    for index, item in enumerate(items):
        path = f"classify_types[{index}]"
        _only_keys(item, {"category_key", "type_name", "description"}, path)
        key = item.get("category_key")
        if not isinstance(key, str) or not CATEGORY_KEY.fullmatch(key) or key in keys:
            _invalid(path + ".category_key", "请用唯一的 1 至 64 位标识符，以字母开头，仅含字母、数字或下划线",
                     "use a unique 1–64 character identifier starting with a letter, using letters, digits or underscores")
        name = _text(item.get("type_name"), path + ".type_name", 100).casefold()
        if name == "unclassified" or name in names:
            _invalid(path + ".type_name", "类别名称须唯一，UNCLASSIFIED 是保留名",
                     "use a unique category name other than UNCLASSIFIED")
        if item.get("description") is not None and (not isinstance(item["description"], str) or len(item["description"]) > 1500):
            _invalid(path + ".description", "最多 1500 个字符",
                     "expected at most 1500 characters")
        keys.add(key)
        names.add(name)


def _config(source, kind, create, lang):
    raw = _read_json(source, lang)
    key = "classify_types" if kind == "classify" else "extract_fields"
    config = {key: raw} if isinstance(raw, list) else raw
    allowed = CREATE_OPTIONS if create and kind == "extract" else set()
    _only_keys(config, {key} | allowed, "--config")
    if kind == "classify":
        _categories(config.get(key))
    else:
        _fields(config.get(key), create)
        for option in ("enable_highlight", "enable_field_value_translation", "enable_confidence"):
            if option in config and not isinstance(config[option], bool):
                _invalid(option, "请填写 true 或 false",
                         "expected true or false")
        if config.get("app_code") is not None and (not isinstance(config["app_code"], str) or len(config["app_code"]) > 64):
            _invalid("app_code", "最多 64 个字符",
                     "expected at most 64 characters")
        if config.get("app_label") is not None:
            labels = config["app_label"]
            if not isinstance(labels, list) or len(labels) > 5 or not all(isinstance(label, str) for label in labels):
                _invalid("app_label", "请提供最多包含五个字符串标签的数组",
                         "expected an array of at most five labels")
    return config


def _invalid_receipt(action, english):
    write = action in ("create", "update", "delete")
    message = f"ADP returned an unverifiable application {action} receipt." if english else f"无法核实 apps {action} 返回的应用回执。"
    fix = "Check apps list or apps get before repeating the request." if english else "请先用 apps list 或 apps get 核对应用状态，再决定是否重试。"
    raise ApiError("INVALID_RESPONSE", message, acceptance_unknown=write, fix=fix if write else None)


def execute(args, client):
    lang = getattr(args, "lang", None) or client.lang
    english = lang.lower().startswith("en")
    try:
        return _execute(args, client, lang, english)
    except _ParameterError as error:
        raise ApiError("INVALID_ARGUMENT", str(error) if english else error.zh) from None


def _execute(args, client, lang, english):
    action = args.apps_action
    app_id = getattr(args, "app_id", None)
    if app_id is not None and not app_id.strip():
        _invalid("APP_ID", "请提供非空应用 ID",
                 "provide a nonempty application ID")
    if action == "list":
        if args.offset < 0:
            _invalid("--offset", "不能小于 0", "expected a nonnegative offset")
        if not 1 <= args.limit <= 1000:
            _invalid("--limit", "每页条数须为 1 至 1000", "expected a page size of 1–1000")
        if args.document_type and args.type not in (None, "extract"):
            _invalid("--document-type", "请使用 --type extract 或省略 --type",
                     "use with --type extract or omit --type")
        params = {"engine_type": args.type or "document", "source": args.source, "offset": args.offset, "limit": args.limit,
                  "with_output_schema": "true" if args.with_output_schema else "false"}
        for key, value in (("document_type", args.document_type), ("app_name", args.name)):
            if value is not None:
                params[key] = value
        data = _data(client.request("GET", client.doc(CATALOG), params=params))
        if not isinstance(data.get("list"), list) or not isinstance(data.get("range"), dict):
            _invalid_receipt(action, english)
    elif action == "get":
        params = {"app_id": app_id}
        if args.config_version:
            params["config_version"] = args.config_version
        data = _data(client.request("GET", client.doc(CATALOG + "/detail"), params=params))
        if data.get("app_id") != app_id:
            _invalid_receipt(action, english)
    elif action in ("create", "update"):
        create = action == "create"
        if not create and args.config_version is not None:
            if args.config is None:
                _invalid("--config-version", "仅修改抽取字段时使用，请同时提供 --config；只改名称或说明时省略",
                         "use only with --config when updating extraction fields; omit for name or description changes")
            if not args.config_version.strip():
                _invalid("--config-version", "请提供非空配置版本", "provide a nonblank configuration version")
        body = {}
        if args.name is not None:
            body["app_name"] = _text(args.name, "--name", 50)
        if args.description is not None:
            if len(args.description) > 1500:
                _invalid("--description", "最多 1500 个字符",
                         "expected at most 1500 characters")
            body["description"] = args.description
        if args.config is not None:
            body.update(_config(args.config, args.type if create else "extract", create, lang))
        if create:
            if not 1 <= args.timeout <= 900:
                _invalid("--timeout", "请填写 1 至 900 秒",
                         "expected 1–900 seconds")
            body["ai_function"] = 1425 if args.type == "extract" else 1426
            data = _data(client.request("POST", client.doc("/v1/app-manage/create"), body, timeout=args.timeout), submitted=True)
            if (data.get("ai_function", 1425) != body["ai_function"]
                    or any(not isinstance(data.get(key), str) or not data[key].strip() for key in ("app_id", "app_name", "config_version"))
                    or (args.type == "classify" and not isinstance(data.get("classify_types"), list))):
                _invalid_receipt(action, english)
            if args.type == "classify":
                try:
                    _categories(data["classify_types"])
                except _ParameterError:
                    _invalid_receipt(action, english)
        else:
            if not body:
                _invalid("apps update", "请提供 --name、--description 或 --config 中至少一项",
                         "provide --name, --description or --config")
            body["app_id"] = app_id
            if args.config_version:
                body["config_version"] = args.config_version
            data = _data(client.request("POST", client.doc(CATALOG + "/extraction/update"), body), submitted=True)
            if data.get("app_id") != app_id:
                _invalid_receipt(action, english)
    elif action == "delete":
        data = _data(client.request("POST", client.doc(CATALOG + "/extraction/delete"), {"app_id": app_id}), submitted=True)
        if data.get("success") is False:
            default = "ADP could not delete the application." if english else "ADP 未能删除该应用。"
            raise ApiError("DELETE_FAILED", data.get("message") or default)
        if data.get("success") is not True:
            _invalid_receipt(action, english)
    else:
        _invalid("apps", "请选择 list、get、create、update 或 delete",
                 "choose list, get, create, update or delete")
    return {"status": "succeeded", "data": data}
