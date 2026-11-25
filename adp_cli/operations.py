"""Document operations and resumable task handling for the CLI."""

import json
import math
import mimetypes
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import url2pathname

from .catalog import (
    CARD_PRESETS, DEFAULT_PARSE_MODE, DEFAULT_SYNC_SECONDS, DEFAULT_WAIT_SECONDS, HEADER_FOOTER_MODES,
    PARSE_APP_ID, RECOGNIZE_MODES, WORKFLOW_TEMPLATE_IDS, presets_for_region,
    resolve_extract_app,
)
from .client import ApiError


TASK_ACTIONS = {
    "parse": ("/v1/app/doc/recognize", "task_id"),
    "extract": ("/v1/app/doc/extract", "task_id"),
    "classify": ("/v1/app/doc/classify", "task_id"),
    "workflow": ("/v1/app/run", "run_id"),
}
DOCUMENT_EXTENSIONS = {
    ".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".ofd", ".md",
}
CLASSIFY_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_DIRECT_FIELDS = 20
WORKFLOW_UPLOAD_CONCURRENCY = 3
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
INVOICE_TYPES = {
    "vat_special_invoice": ("fpCode", "fpNoTaxAmount"),
    "vat_electronic_special_invoice": ("fpCode", "fpNoTaxAmount"),
    "vat_common_invoice": ("fpCode", "fpCRC"),
    "vat_electronic_invoice": ("fpCode", "fpCRC"),
    "vat_roll_invoice": ("fpCode", "fpCRC"),
    "vat_electronic_special_invoice_new": ("fpAmount",),
    "vat_electronic_invoice_new": ("fpAmount",),
    "motor_vehicle_sale_invoice": ("fpCode", "fpNoTaxAmount"),
    "used_car_purchase_invoice": ("fpCode", "fpAmount"),
    "electronic_air_transport": ("fpAmount",),
    "electronic_train_ticket": ("fpAmount",),
}
INVOICE_TYPE_NAMES = {
    "vat_special_invoice": "增值税专用发票",
    "vat_electronic_special_invoice": "增值税电子专用发票",
    "vat_common_invoice": "增值税普通发票",
    "vat_electronic_invoice": "增值税电子普通发票",
    "vat_roll_invoice": "增值税发票卷票",
    "vat_electronic_special_invoice_new": "电子发票增值税专用发票",
    "vat_electronic_invoice_new": "电子发票普通发票",
    "motor_vehicle_sale_invoice": "机动车销售统一发票",
    "used_car_purchase_invoice": "二手车销售统一发票",
    "electronic_air_transport": "电子发票航空运输电子客票行程单",
    "electronic_train_ticket": "电子发票铁路电子客票",
}
INVOICE_VERIFICATION_STATUSES = {
    "查验成功发票一致": "consistent",
    "查验成功发票不一致": "inconsistent",
    "发票不存在": "not_found",
    "未能查验": "unverifiable",
    "查验异常": "unverifiable",
    "不支持查验": "unsupported",
}


def _argument(message):
    return ApiError("INVALID_ARGUMENT", message)


def _text(lang, zh, en):
    return en if isinstance(lang, str) and lang.lower().startswith("en") else zh


def _error(error):
    details = error.as_dict()
    details.setdefault("type", error.code)
    return details


def _read_text(source, lang="zh"):
    if source == "-":
        return sys.stdin.read()
    try:
        return Path(source).read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise ApiError("FILE_NOT_FOUND", _text(lang, f"找不到文件 {source}。", f"File not found: {source}.")) from error
    except (OSError, UnicodeError) as error:
        raise ApiError("FILE_READ_FAILED", _text(lang, f"无法读取 UTF-8 文件 {source}。", f"Cannot read UTF-8 file {source}.")) from error


def _parse_json(text, lang="zh"):
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise _argument(_text(lang, f"JSON 格式有误，第 {error.lineno} 行，第 {error.colno} 列。",
                              f"Invalid JSON at line {error.lineno}, column {error.colno}.")) from error


def _read_json(source, lang="zh"):
    return _parse_json(_read_text(source, lang), lang)


def _url(source, lang="zh"):
    if not source.lower().startswith(("http:", "https:")):
        return None
    try:
        parsed = urlsplit(source)
        if (parsed.hostname and parsed.username is None and parsed.password is None
                and not any(character.isspace() or ord(character) < 32 for character in source)):
            _ = parsed.port
            return parsed
    except ValueError:
        pass
    raise _argument(_text(lang, "请输入可访问且不含用户名或密码的 HTTP(S) 文件地址。",
                          "Provide a valid HTTP(S) file URL without a username or password."))


def _local_path(source, lang="zh"):
    if source.lower().startswith("file:"):
        try:
            parsed = urlsplit(source)
        except ValueError as error:
            raise _argument(_text(lang, "file URL 格式有误。", "Use a valid file URL.")) from error
        if parsed.netloc not in ("", "localhost") or parsed.query or parsed.fragment:
            raise _argument(_text(lang, "file URL 必须指向本机文件。", "A file URL must refer to a local file."))
        return Path(url2pathname(parsed.path))
    return Path(source).expanduser()


def _legacy_urls(entries, lang="zh"):
    urls = []
    for entry in entries:
        if _url(entry, lang):
            urls.append(entry)
            continue
        lines = _read_text(_local_path(entry, lang), lang).splitlines()
        listed = [line.strip() for line in lines if line.strip().lower().startswith(("http:", "https:"))]
        if not listed:
            raise _argument(_text(lang, f"URL 清单 {entry} 中没有 HTTP(S) 文件地址。", f"No HTTP(S) file URLs in {entry}."))
        for url in listed:
            _url(url, lang)
        urls.extend(listed)
    return urls


def _unique_sources(sources, lang="zh"):
    seen = set()
    unique = []
    for source in sources:
        if source.lower().startswith(("http:", "https:")):
            key = ("url", source)
        else:
            path = _local_path(source, lang)
            try:
                canonical = path.resolve()
            except (OSError, RuntimeError):
                canonical = path.absolute()
            key = ("file", os.path.normcase(str(canonical)))
        if key not in seen:
            seen.add(key)
            unique.append(source)
    return unique


def _inputs(args, lang=None):
    lang = lang or getattr(args, "lang", "zh")
    entries = list(getattr(args, "inputs", ()) or ())
    if getattr(args, "legacy_url_input", False):
        entries = _legacy_urls(entries, lang)
    input_list = getattr(args, "input_list", None)
    if input_list:
        entries.extend(line.strip() for line in _read_text(input_list, lang).splitlines() if line.strip())
    extensions = CLASSIFY_EXTENSIONS if args.command == "classify" else DOCUMENT_EXTENSIONS
    sources = []
    for entry in entries:
        if entry.lower().startswith(("http:", "https:")):
            sources.append(entry)
            continue
        path = _local_path(entry, lang)
        if not path.is_dir():
            sources.append(entry)
            continue
        try:
            files = sorted(str(child) for child in path.rglob("*")
                           if not child.is_symlink() and child.is_file() and child.suffix.lower() in extensions)
        except OSError as error:
            raise ApiError("FILE_READ_FAILED", _text(lang, f"无法读取目录 {entry}。", f"Cannot read directory {entry}.")) from error
        if not files:
            raise ApiError("FILE_NOT_FOUND", _text(lang, f"目录中未找到可处理的文档 {entry}。", f"No supported document files in directory {entry}."))
        sources.extend(files)
    return _unique_sources(sources, lang)


def _file_info(source, client, *, workflow=False):
    lang = getattr(client, "lang", "zh")
    parsed = _url(source, lang)
    if parsed:
        name = unquote(parsed.path.rsplit("/", 1)[-1])
        mime_type = mimetypes.guess_type(name)[0]
        if workflow and (not name or not mime_type):
            raise _argument(_text(lang, "工作流文件地址需要可识别的文件名与格式，也可下载后传入本地路径。",
                                  "A workflow URL needs an identifiable filename and format. Alternatively, download it and provide a local path."))
        return {"url": source, "name": name if Path(name).suffix else None, "mime_type": mime_type}
    path = _local_path(source, lang)
    if not path.is_file():
        raise ApiError("FILE_NOT_FOUND", _text(lang, f"找不到本地文件 {source}。", f"Local file not found: {source}."))
    uploaded = client.upload(path)
    url = uploaded.get("download_url")
    if not isinstance(url, str) or not _url(url, lang):
        raise ApiError("INVALID_RESPONSE", _text(lang, "上传响应缺少可访问的文件地址。", "The upload response did not include an accessible file URL."))
    name = uploaded.get("file_name") or path.name
    mime_type = uploaded.get("content_type") or mimetypes.guess_type(name)[0]
    return {"url": url, "name": name, "mime_type": mime_type or "application/octet-stream"}


def _document_payload(source, client, filename=None):
    info = _file_info(source, client)
    name = filename if filename is not None else info["name"]
    return {"file_url": info["url"], **({"file_name": name} if name else {})}


def _usage(envelope):
    data = envelope.get("data")
    inner = data if isinstance(data, dict) else {}
    usage = envelope.get("usage")
    if not isinstance(usage, dict) or not usage:
        usage = inner.get("usage")
    credits = envelope.get("recorded_credits")
    if credits is None:
        credits = inner.get("recorded_credits")
    usage = usage if isinstance(usage, dict) else {}
    values = {}
    has_recorded = _credit_amount(credits)
    has_consumed = _credit_amount(usage.get("credits_consumed"))
    if has_consumed:
        values["credits_consumed"] = usage["credits_consumed"]
    if type(usage.get("num_pages")) is int and usage["num_pages"] >= 0:
        values["num_pages"] = usage["num_pages"]
    breakdown = usage.get("billing_breakdown")
    if isinstance(breakdown, dict):
        allowed = {"recognition", "extraction", "split_classification", "collaboration", "invoice_verification"}
        amounts = {key: amount for key, amount in breakdown.items() if key in allowed and _credit_amount(amount)}
        if amounts:
            values["billing_breakdown"] = amounts
    result = {"usage_status": "available" if has_consumed or has_recorded else "unavailable"}
    if values:
        result["usage"] = values
    if has_recorded:
        result["recorded_credits"] = credits
    return result


def _credit_amount(value):
    return (type(value) is int and value >= 0) or (type(value) is float and value >= 0 and math.isfinite(value))


def _data(envelope, *, submitted=False):
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise ApiError("INVALID_RESPONSE", "ADP 响应缺少结果数据。", acceptance_unknown=submitted)
    return data


def _validate_task(kind, task_id, lang="zh"):
    if not isinstance(kind, str) or kind not in TASK_ACTIONS or not isinstance(task_id, str) or not IDENTIFIER.fullmatch(task_id):
        raise _argument(_text(lang, "请提供有效的任务类型和任务 ID。", "Provide a valid original task type and task ID."))
    return {"kind": kind, "id": task_id}


def _task_path(client, kind, suffix):
    path = TASK_ACTIONS[kind][0] + suffix
    return client.workflow(path) if kind == "workflow" else client.doc(path)


def _task_status(kind, raw):
    if kind in ("parse", "extract"):
        return {"0": "pending", "1": "pending", "2": "pending", "4": "succeeded", "5": "failed", "6": "cancelled"}.get(str(raw))
    if kind == "classify":
        if raw == "success":
            return "succeeded"
        if raw == "failed":
            return "failed"
        if raw == "cancelled":
            return "cancelled"
    if kind == "workflow":
        if raw == "succeeded":
            return "succeeded"
        if raw == "cancelled":
            return "cancelled"
        if raw in ("failed", "timeout"):
            return "failed"
    if raw in ("pending", "running", "paused"):
        return "pending"
    return None


def _task_result(client, reference, envelope, data, status, *, result_kind=None):
    result = {"status": status, "data": data, **_usage(envelope)}
    if reference is not None:
        result["task_ref"] = reference
    if data.get("status") == "paused":
        result["wait_status"] = "paused"
    if status == "pending" and reference is not None:
        result["next_steps"] = [{"message": _text(client.lang, "使用原任务引用继续查询。", "Query the original task to continue."),
                                 "command": f"adp {reference['kind']} query", "arguments": [reference["id"]]}]
    if status == "failed":
        upstream = client.task_failure(envelope)
        extract_result = result_kind == "extract" and data.get("response_type") == "extract"
        if upstream is None:
            tips = envelope.get("tips") if extract_result else None
            fallback = ("The task did not complete successfully." if client.lang.lower().startswith("en")
                        else "任务未成功完成，请查看返回的任务结果。")
            upstream = ApiError("TASK_FAILED", tips if isinstance(tips, str) and tips.strip() else fallback)
        result["error"] = _error(upstream)
        document_kind = result_kind or (reference or {}).get("kind")
        if document_kind in {"parse", "extract"}:
            result["data"] = {key: value for key, value in data.items() if key not in {"message", "error"}}
        result["next_steps"] = [{"message": upstream.message}]
    return result


def _submit_task(client, kind, payload):
    envelope = client.request("POST", _task_path(client, kind, "/create/task"), payload)
    data = _data(envelope, submitted=True)
    task_id = data.get(TASK_ACTIONS[kind][1])
    if not isinstance(task_id, str) or not IDENTIFIER.fullmatch(task_id):
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "ADP 未返回可查询的任务 ID。", "The submission response did not include a valid task ID."), acceptance_unknown=True)
    reference = {"kind": kind, "id": task_id}
    raw = data.get("status")
    return _task_result(client, reference, envelope, data, _task_status(kind, raw) or "pending")


def _query_task(client, reference, timeout=None):
    kind, task_id = reference["kind"], reference["id"]
    path = _task_path(client, kind, f"/query/task/{task_id}")
    envelope = client.request("GET", path, timeout=timeout)
    data = _data(envelope)
    if data.get(TASK_ACTIONS[kind][1]) != task_id:
        raise ApiError("TASK_REFERENCE_MISMATCH", _text(client.lang, "查询响应中的任务 ID 与原任务不一致。", "The response did not match the requested task ID."))
    status = _task_status(kind, data.get("status"))
    if status is None:
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "查询接口未返回可识别的任务状态。", "The query did not return a recognized task status."))
    return _task_result(client, reference, envelope, data, status, result_kind=kind)


def _run_sync(client, kind, payload, timeout=None):
    try:
        envelope = client.request("POST", _task_path(client, kind, ""), payload, timeout=timeout)
    except ApiError as error:
        if error.http_status in {408, 504} or error.api_code == "timeout":
            raise ApiError("REQUEST_TIMEOUT", error.message, http_status=error.http_status,
                           acceptance_unknown=True) from error
        raise
    data = _data(envelope, submitted=True)
    status = _task_status(kind, data.get("status"))
    if status is None or (kind != "workflow" and status == "pending"):
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "同步请求未返回可识别的处理结果。", "The synchronous request did not return a recognized result."), acceptance_unknown=True)
    result_key = {"parse": "doc_recognize_result", "extract": "extraction_result"}.get(kind)
    if status == "succeeded" and result_key and not isinstance(data.get(result_key), list):
        raise ApiError("INVALID_RESPONSE", _text(client.lang, f"同步响应缺少 {result_key} 结果数组，请先核对原请求的受理状态。",
                                                f"The synchronous response did not include a {result_key} result list. Confirm the original request before retrying."),
                       acceptance_unknown=True)

    reference = None
    if kind == "workflow":
        run_id = data.get("run_id")
        if isinstance(run_id, str) and IDENTIFIER.fullmatch(run_id):
            reference = {"kind": kind, "id": run_id}
        elif status != "failed":
            raise ApiError("INVALID_RESPONSE", _text(client.lang, "同步工作流未返回可查询的运行 ID。", "The synchronous workflow response did not include a valid run ID."), acceptance_unknown=True)

    result = _task_result(client, reference, envelope, data, status, result_kind=kind)
    if reference and status == "succeeded" and result["usage_status"] == "unavailable":
        # The synchronous workflow response may not include usage. Query the same run once.
        try:
            queried = _query_task(client, reference, timeout=5)
        except ApiError:
            return result
        if queried["status"] == "succeeded" and ("usage" in queried or "recorded_credits" in queried):
            result.update(_usage(queried))
    return result


def _await_task(client, reference, deadline, latest=None):
    latest = latest or {"status": "pending", "task_ref": reference, "usage_status": "unavailable"}
    interval = 2.0
    failures = 0
    query_error = None
    while latest["status"] == "pending" and latest.get("wait_status") != "paused":
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if query_error:
                return {**latest, "wait_status": "query_failed", "query_error": query_error}
            return {**latest, "wait_status": "timeout"}
        try:
            latest = _query_task(client, reference, timeout=remaining)
        except ApiError as error:
            query_error = _error(error)
            if not error.retryable or failures >= 3:
                return {**latest, "wait_status": "query_failed", "query_error": query_error}
            delay = error.retry_after if error.retry_after is not None else 0.25 * 2 ** failures
            failures += 1
        else:
            if latest["status"] != "pending" or latest.get("wait_status") == "paused":
                return latest
            failures = 0
            query_error = None
            delay = interval
            interval = min(interval * 1.5, 10.0)
        time.sleep(max(0, min(delay, deadline - time.monotonic())))
    return latest


def _parallel(inputs, operation, client=None, *, local_limit=1):
    if len(inputs) <= 1:
        return [operation(value) for value in inputs]
    account_limit = client.get_concurrency_limit() if client is not None else local_limit
    count = min(len(inputs), account_limit)
    if count == 1:
        return [operation(value) for value in inputs]
    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(operation, inputs))


def _wait_seconds(args):
    value = getattr(args, "wait_timeout", None)
    if value is None:
        # A hidden --wait-timeout spelling remains accepted for existing scripts.
        value = getattr(args, "timeout", None) or DEFAULT_WAIT_SECONDS
    if not math.isfinite(value) or value <= 0:
        raise _argument("--timeout 必须大于 0 秒。")
    return value


def _batch(items):
    states = {item["status"] for item in items}
    if "failed" in states and len(states) > 1:
        status = "partial_success"
    elif "pending" in states:
        status = "pending"
    elif len(states) == 1:
        status = states.pop()
    else:
        status = "partial_success"
    return {"status": status, "files": items}


def _document_batch(sources, submit, args, client, *, wait):
    if not sources:
        raise _argument("请提供文件、目录、HTTP(S) URL 或 --input-list。")
    timeout = _wait_seconds(args) if wait else None

    def process(entry):
        index, source = entry
        try:
            result = submit(source)
            if wait and result["status"] == "pending" and "task_ref" in result:
                # A slot covers this file's submission and wait. Queued files
                # start their own polling budget only after being submitted.
                result = {**result, **_await_task(client, result["task_ref"], time.monotonic() + timeout, result)}
        except ApiError as error:
            result = {"status": "failed", "error": _error(error)}
        display_input = source.get("file_name") if isinstance(source, dict) else source
        return {"index": index, **({"input": display_input} if display_input is not None else {}), **result}

    results = _parallel(list(enumerate(sources)), process, client)
    return _batch(results)


def _pages(value, lang="zh"):
    if not value:
        return []
    if isinstance(value, list):
        if all(type(page) is int and page > 0 for page in value):
            return sorted(set(value))
        raise _argument(_text(lang, "页码须从 1 开始。", "Page numbers must start at 1."))
    pages = set()
    for part in value.split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        if not match:
            raise _argument(_text(lang, "页码格式示例为 1,3-5。", "Use page numbers or ranges, e.g. --pages 1,3-5."))
        start = int(match[1])
        end = int(match[2]) if match[2] else start
        if start < 1 or end < start or end - start > 10000:
            raise _argument(_text(lang, "页码须从 1 开始，区间须按升序且长度不超过 10001 页。",
                                  "Page numbers start at 1. Use ascending ranges of at most 10001 pages."))
        pages.update(range(start, end + 1))
    return sorted(pages)


def _fields(fields, lang="zh"):
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_DIRECT_FIELDS:
        raise _argument(_text(lang, f"字段 JSON 必须是包含 1–{MAX_DIRECT_FIELDS} 个字段对象的数组。",
                              f"Field definitions must be a JSON array of 1–{MAX_DIRECT_FIELDS} field objects."))
    normalized = []
    names = set()
    for field in fields:
        if not isinstance(field, dict) or not set(field) <= {"name", "prompt"}:
            raise _argument(_text(lang, "字段对象支持 name 和可选的 prompt。",
                                  "Each field object accepts name and an optional prompt."))
        name, prompt = field.get("name"), field.get("prompt")
        if not isinstance(name, str) or not name.strip() or (prompt is not None and not isinstance(prompt, str)):
            raise _argument(_text(lang, "name 必须是非空字符串，prompt 可为字符串。",
                                  "Provide a nonempty string for name and an optional string for prompt."))
        name = name.strip()
        if name.casefold() in names:
            raise _argument(_text(lang, "字段名称去除首尾空格后必须唯一（忽略大小写）。",
                                  "Field names must be unique after trimming whitespace and ignoring case."))
        names.add(name.casefold())
        normalized.append({**field, "name": name})
    return normalized


def _direct_extract(client, source, fields, timeout=None):
    if isinstance(source, dict):
        file = {"base64": source["file_base64"]}
    else:
        file = {"url": _file_info(source, client)["url"]}
    envelope = client.request("POST", client.doc("/v1/app/doc/extract/direct-fast"),
                              {"file": file, "fields": fields}, timeout=timeout)
    data = _data(envelope, submitted=True)
    if not isinstance(data.get("extraction_result"), list):
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "一次性抽取接口未返回字段结果。", "One-off extraction did not return a list of field values."), acceptance_unknown=True)
    return {"status": "succeeded", "data": data, **_usage(envelope)}


EXTRACT_FLAGS = {
    "with_rec_result": "--with-recognition-result",
    "enable_multi_ticket": "--multi-ticket",
    "enable_invoice_verify": "--verify-invoice",
    "enable_field_value_translation": "--translate-field-values",
    "enable_highlight": "--highlight",
    "enable_confidence": "--confidence",
}


def _parse_config(args, pages, lang):
    remove = bool(getattr(args, "remove_header_footer", False))
    mode = getattr(args, "mode", None) or ("agentic_v2" if remove else DEFAULT_PARSE_MODE)
    if mode not in RECOGNIZE_MODES:
        raise _argument(_text(lang, "请选择 --mode 支持的解析模式。", "Choose a supported --mode."))
    if remove and mode not in HEADER_FOOTER_MODES:
        raise _argument(_text(lang, f"--mode {mode} 不支持 --remove-header-footer。请选 agentic 或 agentic_v2。",
                              f"--mode {mode} cannot remove headers and footers. Use --mode agentic or agentic_v2."))
    highlight = bool(getattr(args, "enable_highlight", False))
    if mode == "thai_ocr" and highlight:
        raise _argument(_text(lang, "--mode thai_ocr 不支持 --highlight。请省略或使用 --highlight=false。",
                              "--mode thai_ocr cannot return source positions. Omit --highlight or use --highlight=false."))
    config = {"recognize_mode": mode, "enable_highlight": int(highlight),
              "remove_header_footer": remove,
              "enable_stamp_recognition": bool(getattr(args, "enable_stamp_recognition", False))}
    if pages:
        config["enable_pdf_parse"] = False
    return config


def _validate_extract_options(client, region, app_id, options, pages, parse_task_id, lang):
    presets = {preset.app_id: preset for preset in presets_for_region("cn")}
    preset = presets.get(app_id)
    if "enable_invoice_verify" in options and region != "cn":
        raise ApiError("UNSUPPORTED_REGION", _text(lang, "发票验真仅支持中国区。", "Invoice verification requires the China region."))
    detail = None
    if preset is None and {"enable_invoice_verify", "enable_multi_ticket"}.intersection(options):
        # An account can own an invoice app with its own ID. Confirm its capability once before submitting the batch.
        detail = _data(client.request("GET", client.doc("/v1/app-catalog/detail"), params={"app_id": app_id}))
        if (detail.get("app_id") != app_id or detail.get("engine_type") != "extract"
                or type(detail.get("ai_function")) is not int):
            raise ApiError("INVALID_RESPONSE", _text(lang, "应用详情未确认该 ID 的业务能力。", "App details did not confirm the requested ID and capability."))
        invoice_key = {1410: "domestic-bills", 1423: "overseas-invoice", 1424: "southeast-asia-invoice"}.get(detail["ai_function"])
        if invoice_key:
            preset = next(item for item in presets.values() if item.key == invoice_key)
    if parse_task_id and preset:
        raise _argument(_text(lang, "--parse-task-id 仅适用于标准版自定义抽取应用，请换用自定义抽取应用 ID。",
                              "--parse-task-id requires a standard custom extraction app ID."))
    if "enable_invoice_verify" in options and (preset is None or preset.key != "domestic-bills"):
        raise _argument(_text(lang, "--verify-invoice 和 --no-verify-invoice 仅适用于国内通用票据，请用 --app domestic-bills 或省略此选项。",
                              "--verify-invoice and --no-verify-invoice require --app domestic-bills; omit this option for other apps."))
    fast_invoices = {"overseas-invoice", "southeast-asia-invoice"}
    if "enable_multi_ticket" in options and (not preset or preset.key not in fast_invoices):
        raise _argument(_text(lang, "--multi-ticket 和 --no-multi-ticket 仅支持 overseas-invoice、southeast-asia-invoice。",
                              "--multi-ticket and --no-multi-ticket require overseas-invoice or southeast-asia-invoice."))
    if preset is not None:
        if pages and preset.key == "domestic-bills":
            raise _argument(_text(lang, "国内通用票据按整份文件处理，请省略 --pages。",
                                  "The domestic general bills preset processes the whole file. Omit --pages."))
        if preset in CARD_PRESETS and len(pages) > 5:
            raise _argument(_text(lang, "卡证每次最多处理 5 页。请用 --pages 选择至多 5 个原始页。",
                                  "Card and ID presets support at most 5 pages per request. Select up to 5 with --pages."))
        supported = {
            "enable_field_value_translation": fast_invoices | {"overseas-invoice-standard", "purchase-order"},
            "enable_highlight": fast_invoices,
            "enable_confidence": fast_invoices,
            "with_rec_result": {"overseas-invoice-standard", "purchase-order"},
        }
        for name, eligible in supported.items():
            if name in options and preset.key not in eligible:
                flag = EXTRACT_FLAGS[name]
                raise _argument(_text(lang, f"{preset.key} 不支持 {flag}。请省略该选项或选择支持的抽取应用。",
                                      f"{preset.key} does not support {flag}. Omit it or select a compatible extraction app."))
    if app_id.startswith("ootb_"):
        if detail is None:
            detail = _data(client.request("GET", client.doc("/v1/app-catalog/detail"), params={"app_id": app_id}))
        if (detail.get("app_id") != app_id or detail.get("source") != "preset"
                or detail.get("engine_type") != "extract"):
            raise ApiError("APPLICATION_NOT_AVAILABLE", _text(lang, "请选择当前账号可用的预置抽取应用。",
                                                            "Select an extraction preset available to this account."))



def _documents(args, client):
    kind = args.command
    lang = getattr(args, "lang", None) or getattr(client, "lang", "zh")
    fields_json = getattr(args, "fields", None)
    fields_file = getattr(args, "fields_file", None)
    parse_task_id = getattr(args, "parse_task_id", None)
    app = getattr(args, "app", None)
    legacy_base64 = getattr(args, "base64", None) or getattr(args, "legacy_base64", None)
    base64_inputs = list(getattr(args, "base64_inputs", None) or ())
    if legacy_base64:
        if base64_inputs:
            raise _argument(_text(lang, "Base64 输入只能选择一种方式。", "Choose one Base64 input form."))
        base64_inputs = [legacy_base64]
    stdin_inputs = base64_inputs.count("-") + int(fields_file == "-") + int(getattr(args, "input_list", None) == "-")
    if stdin_inputs > 1:
        raise _argument(_text(lang, "标准输入只能提供一种内容，请为字段配置或文件清单指定本地路径。",
                              "Use stdin for one input only. Supply a file path for field definitions or the input list."))
    if "-" in base64_inputs:
        content = sys.stdin.read().strip()
        base64_inputs = [content if value == "-" else value for value in base64_inputs]
    if any(not isinstance(value, str) or not value.strip() for value in base64_inputs):
        raise _argument(_text(lang, "Base64 输入须为非空字符串。", "Each Base64 input must be a nonblank string."))
    sources = _inputs(args, lang)
    no_wait = getattr(args, "no_wait", False)
    asynchronous = getattr(args, "async_mode", False) or no_wait
    timeout = getattr(args, "timeout", None)
    if not asynchronous and kind in {"parse", "extract"} and timeout is not None and (type(timeout) is not int or not 1 <= timeout <= 900):
        raise _argument(_text(lang, "--timeout 须为 1 至 900 秒的整数。", "--timeout must be an integer from 1 to 900 seconds."))
    filename = getattr(args, "file_name", None) or None
    if kind == "parse" and app not in (None, PARSE_APP_ID):
        raise _argument(_text(lang, "parse 使用内置解析能力，请移除 --app-id。", "parse uses the built-in parsing capability. Omit --app-id."))
    if base64_inputs:
        if sources:
            raise _argument(_text(lang, "Base64 与其他文件输入二选一。", "Use either Base64 or other file inputs."))
        base_name = Path(filename or "document")
        sources = [{"file_base64": value, "file_name": (filename or "document") if len(base64_inputs) == 1
                    else f"{base_name.stem}_{index + 1}{base_name.suffix}"}
                   for index, value in enumerate(base64_inputs)]
    pages = _pages(getattr(args, "pages", None), lang)
    options = {}
    if kind == "extract":
        for name in EXTRACT_FLAGS:
            value = getattr(args, "verify_invoice" if name == "enable_invoice_verify" else name, None)
            if value is not None:
                options[name] = value
    missing_input = _text(lang, "请提供文件、目录、HTTP(S) URL 或 --input-list。",
                          "Provide a file, directory, HTTP(S) URL or --input-list.")
    if kind == "extract" and app is None:
        if fields_json is None and fields_file is None:
            raise _argument(_text(lang, "请选择 --app 使用已有应用，或用 --fields/--fields-file 指定本次抽取字段。",
                                  "Select an existing app with --app or provide one-off fields with --fields/--fields-file."))
        incompatible = [EXTRACT_FLAGS[name] if enabled else EXTRACT_FLAGS[name] + "=false"
                        for name, enabled in options.items()]
        if pages:
            incompatible.append("--pages")
        if parse_task_id:
            incompatible.append("--parse-task-id")
        if asynchronous:
            incompatible.append("--no-wait" if no_wait else "--async")
        if filename:
            incompatible.append("--file-name")
        if incompatible:
            flags = ", ".join(incompatible)
            raise _argument(_text(lang, f"{flags} 需要 --app。一次性字段仅支持同步抽取，请省略这些选项或指定应用。",
                                  f"{flags} requires --app. Omit these options for synchronous one-off extraction or select an extraction app."))
        if fields_json is not None:
            fields = _fields(_parse_json(fields_json, lang), lang)
        elif fields_file is not None:
            fields = _fields(_read_json(fields_file, lang), lang)
        if not sources:
            raise _argument(missing_input)
        client.connect()
        return _document_batch(sources, lambda source: _direct_extract(client, source, fields, timeout),
                               args, client, wait=False)

    if kind in ("classify", "extract") and (not isinstance(app, str) or not app.strip()):
        raise _argument(_text(lang, "请使用 --app 提供应用 ID。", "Provide an application ID with --app."))
    if parse_task_id:
        if sources or base64_inputs or kind != "extract":
            raise _argument(_text(lang, "--parse-task-id 与文件输入二选一，用于标准版自定义抽取。",
                                  "Use either --parse-task-id or file inputs with a standard custom extraction app."))
        if not re.fullmatch(r"[0-9a-fA-F]{32}", parse_task_id):
            raise _argument(_text(lang, "--parse-task-id 须为成功解析任务的 32 位十六进制 ID。",
                                  "Use a 32-digit hexadecimal ID from a successful parse for --parse-task-id."))
        sources = [None]
    if not sources:
        raise _argument(missing_input)
    model_params = {"pages": pages} if pages else {}
    if kind == "parse":
        model_params["recognize_config"] = _parse_config(args, pages, lang)
    region = client.connect()
    if kind == "parse":
        app_id = PARSE_APP_ID
    elif kind == "extract":
        try:
            app_id = resolve_extract_app(app.strip(), region)
        except ValueError as error:
            raise ApiError("UNSUPPORTED_REGION", str(error)) from error
        _validate_extract_options(client, region, app_id, options, pages, parse_task_id, lang)
    else:
        app_id = app.strip()
        if app_id == PARSE_APP_ID or any(app_id in (preset.key, preset.app_id)
                                        for preset in presets_for_region("cn")):
            raise _argument(_text(lang, "请为分类传入已有分类应用 ID。",
                                  "Provide an existing classification app ID with --app."))

    def submit(source):
        if isinstance(source, str) and (kind == "classify" or (kind == "extract" and pages)):
            parsed = _url(source, lang)
            name = unquote(parsed.path) if parsed else source
            ext = Path(name).suffix.lower()
            if kind == "classify" and ext in DOCUMENT_EXTENSIONS - CLASSIFY_EXTENSIONS:
                raise _argument(_text(lang, f"分类支持 PDF、PNG、JPEG，请更换 {ext} 文件。",
                                      f"Classification supports PDF, PNG and JPEG. Choose one of these instead of {ext}."))
            if kind == "extract" and ext == ".md" and pages != [1]:
                raise _argument(_text(lang, "原生 Markdown 仅有第 1 页，请省略 --pages 或传 1。",
                                      "Native Markdown has only page 1. Omit --pages or use --pages 1."))
        if parse_task_id:
            source_fields = {"file_url": f"jobid://{parse_task_id}"}
        elif isinstance(source, dict):
            source_fields = source
        else:
            source_fields = _document_payload(source, client, filename)
        body = {"app_id": app_id, **source_fields, **options}
        if model_params:
            body["model_params"] = model_params
        if asynchronous:
            return _submit_task(client, kind, body)
        sync_timeout = timeout if timeout is not None else DEFAULT_SYNC_SECONDS
        return _run_sync(client, kind, body, sync_timeout)

    return _document_batch(sources, submit, args, client, wait=asynchronous and not no_wait)


def _verify_invoice(args, client):
    lang = client.lang
    body = _read_json(args.input, lang)
    if not isinstance(body, dict):
        raise _argument(_text(lang, "验真 JSON 必须是单张发票的字段对象。", "Provide a JSON object with printed details for one invoice."))
    invoice_type = body.get("type_key", "vat_electronic_invoice_new")
    if not isinstance(invoice_type, str) or invoice_type not in INVOICE_TYPES:
        raise _argument(_text(lang, "type_key 须使用受支持的国内发票票种。", "Choose a supported mainland Chinese invoice type_key. See adp verify-invoice --help."))
    required = ("fpNumber", "fpDate", *INVOICE_TYPES[invoice_type])
    missing = [field for field in required if not isinstance(body.get(field), str) or not body[field].strip()]
    if missing:
        raise _argument(_text(lang, "请按票种提供非空字符串字段 ", "Provide these invoice details as nonblank strings: ") + ", ".join(missing))
    if client.connect() != "cn":
        raise ApiError("UNSUPPORTED_REGION", _text(lang, "发票验真当前仅在中国区提供。", "Invoice verification is available in the China region."))
    envelope = None
    try:
        envelope = client.request("POST", client.doc("/v1/app/invoice/verify"), body)
        data = _data(envelope, submitted=True)
    except ApiError as error:
        return {"status": "failed", "error": _error(error), **_usage(envelope or {})}
    result = data.get("result")
    verdict = result.get("fpVerification") if isinstance(result, dict) else None
    verification_status = INVOICE_VERIFICATION_STATUSES.get(verdict.strip(), "unknown") if isinstance(verdict, str) else "unknown"
    output = {"status": "succeeded", "verification_status": verification_status, "data": data, **_usage(envelope)}
    failures = {
        "unverifiable": ("INVOICE_UNVERIFIABLE", _text(lang, "未能完成查验，请查看原始验真提示。", "The invoice could not be verified. See the original verification result.")),
        "unsupported": ("INVOICE_VERIFICATION_UNSUPPORTED", _text(lang, "当前发票不支持查验，请查看原始验真提示。", "The invoice is unsupported. See the original verification result.")),
        "unknown": ("INVOICE_VERIFICATION_UNKNOWN", _text(lang, "无法判定验真结论，请查看原始验真结果。", "The invoice verification result is unknown. See the original result.")),
    }
    if verification_status in failures:
        code, message = failures[verification_status]
        reason = result.get("fpVerificationMsg") if isinstance(result, dict) else None
        if isinstance(reason, str) and reason.strip():
            message = reason
        output.update(status="failed", error=_error(ApiError(code, message, retryable=False)))
    return output


def _workflow(args, client):
    template = args.template
    if template not in WORKFLOW_TEMPLATE_IDS:
        raise _argument(_text(client.lang, "请选择受支持的工作流模板键。", "Select a supported workflow template key."))
    sources = _inputs(args)
    if not sources:
        raise _argument(_text(client.lang, "请为工作流提供至少一份材料。", "Provide at least one file for the workflow."))
    no_wait = getattr(args, "no_wait", False)
    asynchronous = getattr(args, "async_mode", False) or no_wait
    timeout = _wait_seconds(args) if asynchronous and not no_wait else None
    client.connect()
    files = _parallel(sources, lambda source: _file_info(source, client, workflow=True),
                      local_limit=WORKFLOW_UPLOAD_CONCURRENCY)
    payload = {"application_id": WORKFLOW_TEMPLATE_IDS[template], "files": files}
    if not asynchronous:
        return _run_sync(client, "workflow", payload, getattr(args, "timeout", None))
    submitted = _submit_task(client, "workflow", payload)
    if no_wait:
        return submitted
    return _await_task(client, submitted["task_ref"], time.monotonic() + timeout, submitted)


def _query_refs(args, lang="zh"):
    kind = getattr(args, "task_type", None) or args.command
    if kind not in TASK_ACTIONS or kind != args.command:
        raise _argument(_text(lang, "任务类型必须与当前业务命令一致。", "The task type must match the current command."))
    ids = getattr(args, "task_ids", ()) or ()
    path = getattr(args, "file", None)
    task_ref = getattr(args, "task_ref", None)
    forms = (bool(ids), path is not None, task_ref is not None)
    if not any(forms):
        raise _argument(_text(lang, "请提供任务 ID，或使用 --file / --task-ref 指定原任务。",
                              "Provide a task ID, or use --file / --task-ref to identify the original task."))
    if sum(forms) > 1:
        raise _argument(_text(lang, "任务标识只能选择一种：任务 ID、--file 或 --task-ref。",
                              "Choose one task identifier form: IDs, --file or --task-ref."))
    if task_ref is not None:
        reference = _parse_json(task_ref, lang)
        if not isinstance(reference, dict) or set(reference) != {"kind", "id"}:
            raise _argument(_text(lang, "--task-ref 必须是只包含 kind 和 id 的 JSON 对象。",
                                  "--task-ref requires a JSON object containing exactly kind and id."))
        reference = _validate_task(reference["kind"], reference["id"], lang)
        if reference["kind"] != kind:
            raise _argument(_text(lang, f"该引用属于 {reference['kind']}，请使用 adp {reference['kind']} query。",
                                  f"This reference belongs to {reference['kind']}. Use adp {reference['kind']} query."))
        return [reference], 0
    if path is None:
        return [_validate_task(kind, identifier, lang) for identifier in ids], 0

    manifest = _read_json(path, lang)
    if isinstance(manifest, dict) and isinstance(manifest.get("files"), list):
        entries = manifest["files"]
    elif isinstance(manifest, dict) and isinstance(manifest.get("tasks"), list):
        entries = manifest["tasks"]
    else:
        entries = manifest if isinstance(manifest, list) else [manifest]
    refs, skipped = [], 0
    for entry in entries:
        if isinstance(entry, dict) and "task_ref" in entry:
            entry = entry["task_ref"]
            if not isinstance(entry, dict) or set(entry) != {"kind", "id"}:
                raise _argument(_text(lang, "清单中的 task_ref 须包含且仅包含 kind 和 id。",
                                      "Each manifest task_ref must contain exactly kind and id."))
        if isinstance(entry, dict):
            entry_kind = entry["kind"] if "kind" in entry else kind
            identifier = entry.get("id") or entry.get("task_id") or entry.get("run_id")
            if identifier is None and (entry.get("error") or entry.get("status") == "failed"):
                skipped += 1
                continue
        else:
            entry_kind, identifier = kind, entry
        reference = _validate_task(entry_kind, identifier, lang)
        if entry_kind == kind:
            refs.append(reference)
        else:
            skipped += 1
    if not refs:
        raise _argument(_text(lang, f"清单中没有可查询的 {kind} 任务，已跳过 {skipped} 项。",
                              f"The manifest contains no queryable {kind} tasks; skipped {skipped} entries."))
    return refs, skipped


def _task_batch(items, skipped, kind, lang):
    result = _batch(items)
    if skipped:
        result["skipped_tasks"] = skipped
        result["warnings"] = [{"code": "TASKS_SKIPPED", "message": _text(
            lang, f"已跳过 {skipped} 项其他类型或未成功提交的任务，仅处理 {kind} 任务。",
            f"Skipped {skipped} entries of other types or unsuccessful submissions; only {kind} tasks were processed.")}]
    return result


def _query(args, client):
    references, skipped = _query_refs(args, client.lang)
    watch = getattr(args, "watch", False)
    timeout = _wait_seconds(args) if watch else None
    client.connect()

    def get(entry):
        index, reference = entry
        try:
            result = (_await_task(client, reference, time.monotonic() + timeout)
                      if watch else _query_task(client, reference))
        except ApiError as error:
            result = {"status": "failed", "task_ref": reference, "error": _error(error)}
        return {"index": index, **result}

    return _task_batch(_parallel(list(enumerate(references)), get, client), skipped, args.command, client.lang)


def _cancel_task(client, reference):
    if reference["kind"] == "workflow":
        return {
            "action": "cancel", "status": "failed", "task_ref": reference,
            "error": _error(ApiError("TASK_CANCELLATION_UNSUPPORTED", _text(client.lang, "工作流仅支持查询。", "Workflow tasks support query and query --watch."))),
        }
    envelope = client.request("POST", _task_path(client, reference["kind"], f"/cancel/task/{reference['id']}"),
                              timeout=30)
    data = envelope.get("data") if isinstance(envelope, dict) else None
    valid = (
        isinstance(data, dict) and data.get("task_id") == reference["id"]
        and isinstance(data.get("status"), str)
        and data["status"] in {"cancelled", "running", "succeeded", "failed"}
        and type(data.get("cancelled")) is bool and type(data.get("already_cancelled")) is bool
        and data["cancelled"] == (data["status"] == "cancelled")
        and (not data["already_cancelled"] or data["cancelled"])
    )
    if not valid:
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "无法确认取消结果，请查询原任务确认状态。", "The cancellation receipt could not be confirmed. Query the original task for its current status."), acceptance_unknown=True)
    result = {"action": "cancel", "task_ref": reference, "data": data,
              "status": "succeeded" if data["cancelled"] else "failed"}
    if not data["cancelled"]:
        result["error"] = _error(ApiError(
            "TASK_NOT_CANCELLABLE", _text(client.lang, "任务已被领取、过期或结束，当前无法取消。", "The task has been claimed, expired or finished and cannot be cancelled.")))
    return result


def _manage_tasks(args, client):
    if getattr(args, "operation", None) == "query":
        return _query(args, client)
    if getattr(args, "watch", False):
        raise _argument(_text(client.lang, "取消任务不支持 --watch；取消后请使用原任务引用查询。", "Cancellation does not accept --watch. Query the original reference afterwards."))
    references, skipped = _query_refs(args, client.lang)
    if any(reference["kind"] != "workflow" for reference in references):
        client.connect()

    def cancel(entry):
        index, reference = entry
        try:
            result = _cancel_task(client, reference)
        except ApiError as error:
            result = {"action": "cancel", "status": "failed", "task_ref": reference, "error": _error(error)}
        if result["status"] == "failed":
            result["next_steps"] = [{
                "message": _text(client.lang, "使用原任务引用查询实际状态。", "Query the original reference for the current status."),
                "command": f"adp {reference['kind']} query", "arguments": [reference["id"]],
            }]
        return {"index": index, **result}

    return {"action": "cancel", **_task_batch(_parallel(list(enumerate(references)), cancel, client),
                                              skipped, args.command, client.lang)}


def _feedback(args, client):
    content = _read_text(args.content_file, client.lang).strip()
    if not 1 <= len(content) <= 1000:
        raise _argument(_text(client.lang, "反馈正文须为 1–1000 个字符。", "Feedback must contain 1–1000 characters."))
    attachments = [_local_path(source) for source in (getattr(args, "attachment", ()) or ())]
    envelope = client.feedback(args.type, content, attachments,
                               allow_follow_up=not getattr(args, "no_follow_up", False))
    data = _data(envelope, submitted=True)
    if not isinstance(data.get("id"), str) or not data["id"].strip():
        raise ApiError("INVALID_RESPONSE", _text(client.lang, "未收到反馈编号，请保存摘要。", "No feedback ID was returned. Keep the original feedback summary."), acceptance_unknown=True)
    return {"status": "succeeded", "data": data}


def _credit(client):
    data = client.request("GET", client.doc("/v1/user/payment"))
    return {"status": "succeeded", "data": data}


def _webhook(args, client):
    command = args.webhook_command
    if command == "events":
        response = client.request("GET", client.doc("/v1/webhook/events"))
    elif command in {"list", "get-config"}:
        app_id = getattr(args, "app_id", None)
        suffix = "?" + urlencode({"app_id": app_id}) if app_id else ""
        response = client.request("GET", client.doc("/v1/webhook/list" + suffix))
    else:
        webhook_id = getattr(args, "webhook_id", None)
        body = {"webhook_id": webhook_id} if webhook_id else {}
        route = "logs" if command == "log" else command
        if command in ("create", "update"):
            url = args.webhook_url
            if not _url(url):
                raise _argument(_text(client.lang, "Webhook 地址须为 HTTP(S) URL。", "--webhook-url requires an HTTP(S) endpoint."))
            types = [item.strip() for item in args.event_types.split(",") if item.strip()]
            if not types:
                raise _argument(_text(client.lang, "--event-types 至少需要一个事件。", "Provide at least one event in --event-types."))
            body.update(webhook_url=url, event_types=types)
            app_ids = [item.strip() for item in (getattr(args, "app_id", None) or "").split(",") if item.strip()]
            if app_ids:
                body["app_id"] = app_ids
        if command == "log":
            if getattr(args, "page_size", None) is not None and args.page_size > 100:
                raise _argument("--page-size: 1–100")
            for key in ("start_time", "end_time", "page", "page_size"):
                value = getattr(args, key, None)
                if value:
                    body[key] = value
        response = client.request("POST", client.doc("/v1/webhook/" + route), body)
    return {"status": "succeeded", "data": response.get("data", response)}


def execute(args, client):
    operation = getattr(args, "operation", None)
    if args.command in TASK_ACTIONS and operation in {"query", "cancel"}:
        return _manage_tasks(args, client)
    if args.command in ("parse", "extract", "classify"):
        return _documents(args, client)
    if args.command == "verify-invoice":
        return _verify_invoice(args, client)
    if args.command == "workflow":
        return _workflow(args, client)
    if args.command == "feedback":
        return _feedback(args, client)
    if args.command == "credit":
        return _credit(client)
    if args.command == "webhook":
        return _webhook(args, client)
    raise _argument("未知业务命令。")
