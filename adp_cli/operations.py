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
    BATCH_CONCURRENCY, DEFAULT_WAIT_SECONDS, DOMESTIC_BILLS_APP_ID,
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
    "不支持查验": "unsupported",
}


def _argument(message):
    return ApiError("INVALID_ARGUMENT", message)


def _error(error):
    details = error.as_dict()
    details.setdefault("type", error.code)
    return details


def _read_text(source):
    if source == "-":
        return sys.stdin.read()
    try:
        return Path(source).read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise ApiError("FILE_NOT_FOUND", f"找不到文件 {source}。") from error
    except (OSError, UnicodeError) as error:
        raise ApiError("FILE_READ_FAILED", f"无法读取 UTF-8 文件 {source}。") from error


def _parse_json(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise _argument(f"JSON 格式有误，第 {error.lineno} 行，第 {error.colno} 列。") from error


def _read_json(source):
    return _parse_json(_read_text(source))


def _url(source):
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
    raise _argument("请输入可访问且不含用户名或密码的 HTTP(S) 文件地址。")


def _local_path(source):
    if source.lower().startswith("file:"):
        try:
            parsed = urlsplit(source)
        except ValueError as error:
            raise _argument("file URL 格式有误。") from error
        if parsed.netloc not in ("", "localhost") or parsed.query or parsed.fragment:
            raise _argument("file URL 必须指向本机文件。")
        return Path(url2pathname(parsed.path))
    return Path(source).expanduser()


def _legacy_urls(entries):
    urls = []
    for entry in entries:
        if _url(entry):
            urls.append(entry)
            continue
        lines = _read_text(_local_path(entry)).splitlines()
        listed = [line.strip() for line in lines if line.strip().lower().startswith(("http:", "https:"))]
        if not listed:
            raise _argument(f"URL 清单 {entry} 中没有 HTTP(S) 文件地址。")
        for url in listed:
            _url(url)
        urls.extend(listed)
    return urls


def _unique_sources(sources):
    seen = set()
    unique = []
    for source in sources:
        if source.lower().startswith(("http:", "https:")):
            key = ("url", source)
        else:
            path = _local_path(source)
            try:
                canonical = path.resolve()
            except (OSError, RuntimeError):
                canonical = path.absolute()
            key = ("file", os.path.normcase(str(canonical)))
        if key not in seen:
            seen.add(key)
            unique.append(source)
    return unique


def _inputs(args):
    entries = list(getattr(args, "inputs", ()) or ())
    if getattr(args, "legacy_url_input", False):
        entries = _legacy_urls(entries)
    input_list = getattr(args, "input_list", None)
    if input_list:
        entries.extend(line.strip() for line in _read_text(input_list).splitlines() if line.strip())
    extensions = CLASSIFY_EXTENSIONS if args.command == "classify" else DOCUMENT_EXTENSIONS
    sources = []
    for entry in entries:
        if entry.lower().startswith(("http:", "https:")):
            sources.append(entry)
            continue
        path = _local_path(entry)
        if not path.is_dir():
            sources.append(entry)
            continue
        try:
            files = sorted(str(child) for child in path.rglob("*")
                           if not child.is_symlink() and child.is_file() and child.suffix.lower() in extensions)
        except OSError as error:
            raise ApiError("FILE_READ_FAILED", f"无法读取目录 {entry}。") from error
        if not files:
            raise ApiError("FILE_NOT_FOUND", f"目录中未找到可处理的文档 {entry}。")
        sources.extend(files)
    return _unique_sources(sources)


def _file_info(source, client, *, workflow=False):
    parsed = _url(source)
    if parsed:
        name = unquote(parsed.path.rsplit("/", 1)[-1])
        mime_type = mimetypes.guess_type(name)[0]
        if workflow and (not name or not mime_type):
            raise _argument("工作流文件地址需要可识别的文件名与格式，也可下载后传入本地路径。")
        return {"url": source, "name": name if Path(name).suffix else None, "mime_type": mime_type}
    path = _local_path(source)
    if not path.is_file():
        raise ApiError("FILE_NOT_FOUND", f"找不到本地文件 {source}。")
    uploaded = client.upload(path)
    url = uploaded.get("download_url")
    if not isinstance(url, str) or not _url(url):
        raise ApiError("INVALID_RESPONSE", "上传响应缺少可访问的文件地址。")
    name = uploaded.get("file_name") or path.name
    mime_type = uploaded.get("content_type") or mimetypes.guess_type(name)[0]
    return {"url": url, "name": name, "mime_type": mime_type or "application/octet-stream"}


def _document_payload(source, client):
    info = _file_info(source, client)
    return {"file_url": info["url"], **({"file_name": info["name"]} if info["name"] else {})}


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
    has_recorded = _credit_amount(credits)
    has_consumed = _credit_amount(usage.get("credits_consumed"))
    result = {"usage_status": "available" if has_consumed or has_recorded else "unavailable"}
    if usage:
        result["usage"] = usage
    if has_recorded:
        result["recorded_credits"] = credits
    return result


def _credit_amount(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _data(envelope, *, submitted=False):
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise ApiError("INVALID_RESPONSE", "ADP 响应缺少结果数据。", acceptance_unknown=submitted)
    return data


def _validate_task(kind, task_id):
    if not isinstance(kind, str) or kind not in TASK_ACTIONS or not isinstance(task_id, str) or not IDENTIFIER.fullmatch(task_id):
        raise _argument("请提供有效的任务类型和任务 ID。")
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


def _task_result(client, reference, envelope, data, status):
    result = {"status": status, "data": data, **_usage(envelope)}
    if reference is not None:
        result["task_ref"] = reference
    if data.get("status") == "paused":
        result["wait_status"] = "paused"
    if status == "failed":
        upstream = client.task_failure(envelope)
        if upstream is None:
            upstream = ApiError("TASK_FAILED", "任务未成功完成，请查看返回的任务结果。")
        result["error"] = _error(upstream)
    return result


def _submit_task(client, kind, payload):
    envelope = client.request("POST", _task_path(client, kind, "/create/task"), payload)
    data = _data(envelope, submitted=True)
    task_id = data.get(TASK_ACTIONS[kind][1])
    if not isinstance(task_id, str) or not IDENTIFIER.fullmatch(task_id):
        raise ApiError("INVALID_RESPONSE", "ADP 未返回可查询的任务 ID。", acceptance_unknown=True)
    reference = {"kind": kind, "id": task_id}
    raw = data.get("status")
    return _task_result(client, reference, envelope, data, _task_status(kind, raw) or "pending")


def _query_task(client, reference, timeout=None):
    kind, task_id = reference["kind"], reference["id"]
    path = _task_path(client, kind, f"/query/task/{task_id}")
    envelope = client.request("GET", path, timeout=timeout)
    data = _data(envelope)
    if data.get(TASK_ACTIONS[kind][1]) != task_id:
        raise ApiError("TASK_REFERENCE_MISMATCH", "查询响应中的任务 ID 与原任务不一致。")
    status = _task_status(kind, data.get("status"))
    if status is None:
        raise ApiError("INVALID_RESPONSE", "查询接口未返回可识别的任务状态。")
    return _task_result(client, reference, envelope, data, status)


def _run_sync(client, kind, payload, timeout=None):
    envelope = client.request("POST", _task_path(client, kind, ""), payload, timeout=timeout)
    data = _data(envelope, submitted=True)
    status = _task_status(kind, data.get("status"))
    if status is None or (kind != "workflow" and status == "pending"):
        raise ApiError("INVALID_RESPONSE", "同步请求未返回可识别的处理结果。", acceptance_unknown=True)

    reference = None
    if kind == "workflow":
        run_id = data.get("run_id")
        if isinstance(run_id, str) and IDENTIFIER.fullmatch(run_id):
            reference = {"kind": kind, "id": run_id}
        elif status != "failed":
            raise ApiError("INVALID_RESPONSE", "同步工作流未返回可查询的运行 ID。", acceptance_unknown=True)

    result = _task_result(client, reference, envelope, data, status)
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


def _parallel(inputs, operation, args):
    count = getattr(args, "concurrency", None)
    if count is None:
        count = BATCH_CONCURRENCY
    if count < 1:
        raise _argument("--concurrency 必须是正整数。")
    if len(inputs) == 1 or count == 1:
        return [operation(value) for value in inputs]
    with ThreadPoolExecutor(max_workers=min(len(inputs), count)) as pool:
        return list(pool.map(operation, inputs))


def _wait_seconds(args):
    value = getattr(args, "wait_timeout", None)
    if value is None:
        return DEFAULT_WAIT_SECONDS
    if not math.isfinite(value) or value <= 0:
        raise _argument("--wait-timeout 必须大于 0 秒。")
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
        except ApiError as error:
            result = {"status": "failed", "error": _error(error)}
        return {"index": index, **({"input": source} if source is not None else {}), **result}

    results = _parallel(list(enumerate(sources)), process, args)
    if wait:
        deadline = time.monotonic() + timeout

        def poll(entry):
            if entry["status"] == "pending" and "task_ref" in entry:
                return {**entry, **_await_task(client, entry["task_ref"], deadline, entry)}
            return entry

        results = _parallel(results, poll, args)
    return _batch(results)


def _pages(value):
    if not value:
        return []
    if isinstance(value, list):
        if all(type(page) is int and page > 0 for page in value):
            return sorted(set(value))
        raise _argument("页码须从 1 开始。")
    pages = set()
    for part in value.split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        if not match:
            raise _argument("页码格式示例为 1,3-5。")
        start = int(match[1])
        end = int(match[2]) if match[2] else start
        if start < 1 or end < start or end - start > 10000:
            raise _argument("页码须从 1 开始，区间须按升序且长度不超过 10001 页。")
        pages.update(range(start, end + 1))
    return sorted(pages)


def _fields(fields):
    if not isinstance(fields, list) or not 1 <= len(fields) <= MAX_DIRECT_FIELDS:
        raise _argument(f"字段 JSON 必须是包含 1–{MAX_DIRECT_FIELDS} 个字段对象的数组。")
    normalized = []
    names = set()
    for field in fields:
        if not isinstance(field, dict) or not set(field) <= {"name", "prompt"}:
            raise _argument("字段对象支持 name 和可选的 prompt。")
        name, prompt = field.get("name"), field.get("prompt")
        if not isinstance(name, str) or not name.strip() or (prompt is not None and not isinstance(prompt, str)):
            raise _argument("name 必须是非空字符串，prompt 可为字符串。")
        name = name.strip()
        if name.casefold() in names:
            raise _argument("字段名称去除首尾空格后必须唯一。")
        names.add(name.casefold())
        normalized.append({**field, "name": name})
    return normalized


def _recommend_fields(client, url, timeout):
    envelope = client.request("POST", client.doc("/v1/app-manage/field-config/generate"),
                              {"file_url": url}, timeout=timeout)
    recommendations = _data(envelope).get("extract_fields")
    if not isinstance(recommendations, list):
        raise ApiError("INVALID_RESPONSE", "字段推荐接口未返回字段列表。")
    fields = []
    names = set()
    for recommendation in recommendations:
        if not isinstance(recommendation, dict):
            continue
        name = recommendation.get("field_name")
        if not isinstance(name, str):
            continue
        name = name.strip()
        if not name or name.casefold() in names:
            continue
        names.add(name.casefold())
        field = {"name": name}
        prompt = recommendation.get("field_prompt")
        if isinstance(prompt, str) and prompt.strip():
            field["prompt"] = prompt.strip()
        fields.append(field)
        if len(fields) == MAX_DIRECT_FIELDS:
            break
    if not fields:
        raise ApiError("INVALID_RESPONSE", "字段推荐接口未返回可抽取的字段。", fix="可用 --fields 或 --app 指定抽取内容。")
    return fields


def _direct_extract(client, source, fields, timeout=None):
    url = _file_info(source, client)["url"]
    automatic = fields is None
    if automatic:
        fields = _recommend_fields(client, url, timeout)
    body = {"file": {"url": url}, "fields": fields}
    envelope = client.request("POST", client.doc("/v1/app/doc/extract/direct-fast"), body, timeout=timeout)
    data = _data(envelope, submitted=True)
    if not isinstance(data.get("extraction_result"), list):
        raise ApiError("INVALID_RESPONSE", "自定义抽取接口未返回字段结果。", acceptance_unknown=True)
    result = {"status": "succeeded", "data": data, **_usage(envelope)}
    if automatic:
        result["fields_used"] = fields
    return result


def _documents(args, client):
    kind = args.command
    sources = _inputs(args)
    fields_json = getattr(args, "fields", None)
    fields_file = getattr(args, "fields_file", None)
    parse_task_id = getattr(args, "parse_task_id", None)
    app = getattr(args, "app", None)
    legacy_base64 = getattr(args, "base64", None) or getattr(args, "legacy_base64", None)
    no_wait = getattr(args, "no_wait", False)
    asynchronous = getattr(args, "async_mode", False) or no_wait
    timeout = getattr(args, "timeout", None)
    pages = _pages(getattr(args, "pages", None))
    verify_invoice = getattr(args, "verify_invoice", False)
    if kind == "extract" and app is None:
        if parse_task_id or pages or verify_invoice or asynchronous or legacy_base64:
            raise _argument("自动推荐与按字段抽取仅支持同步文件抽取。需要异步、验真或复用解析任务时请指定 --app。")
        fields = None
        if fields_json is not None:
            fields = _fields(_parse_json(fields_json))
        elif fields_file is not None:
            fields = _fields(_read_json(fields_file))
        if sources:
            client.connect()
        return _document_batch(sources, lambda source: _direct_extract(client, source, fields, timeout),
                               args, client, wait=False)

    if kind in ("classify", "extract") and (not isinstance(app, str) or not app.strip()):
        raise _argument("请使用 --app 提供应用。")
    if parse_task_id:
        if sources or legacy_base64 or kind != "extract":
            raise _argument("--parse-task-id 与文件输入二选一，用于标准版自定义抽取。")
        _validate_task("parse", parse_task_id)
        sources = [None]
    if legacy_base64:
        if sources:
            raise _argument("Base64 与其他文件输入二选一。")
        sources = [None]
    if not sources:
        raise _argument("请提供文件、目录、HTTP(S) URL 或 --input-list。")
    model_params = {"pages": pages} if pages else {}
    if kind == "extract":
        model_params["disable_collaboration"] = True
    if kind == "parse":
        mode = getattr(args, "mode", None)
        if mode and mode not in RECOGNIZE_MODES:
            raise _argument("请选择受支持的解析模式。")
        recognize_config = {"recognize_mode": mode} if mode else {}
        if pages:
            recognize_config["enable_pdf_parse"] = False
        if recognize_config:
            model_params["recognize_config"] = recognize_config
    region = client.connect()
    if kind == "parse":
        app_id = app or PARSE_APP_ID
    elif kind == "extract":
        try:
            app_id = resolve_extract_app(app.strip(), region)
        except ValueError as error:
            raise ApiError("UNSUPPORTED_REGION", str(error)) from error
    else:
        app_id = app.strip()
        if app_id == PARSE_APP_ID or any(app_id in (preset.key, preset.app_id)
                                        for preset in presets_for_region("cn")):
            raise _argument("请为分类传入已有分类应用 ID。")
    if parse_task_id and any(preset.app_id == app_id for preset in presets_for_region(region)):
        raise _argument("复用解析结果需要标准版自定义抽取的应用 ID。")
    if verify_invoice and (region != "cn" or app_id != DOMESTIC_BILLS_APP_ID):
        raise ApiError("UNSUPPORTED_REGION", "抽取时验真仅适用于中国区国内通用票据。")

    def submit(source):
        if parse_task_id:
            source_fields = {"file_url": f"jobid://{parse_task_id}"}
        elif legacy_base64:
            source_fields = {"file_base64": legacy_base64}
            filename = getattr(args, "file_name", None)
            if filename:
                source_fields["file_name"] = filename
        else:
            source_fields = _document_payload(source, client)
        body = {"app_id": app_id, **source_fields}
        if model_params:
            body["model_params"] = model_params
        if verify_invoice:
            body["enable_invoice_verify"] = True
        if asynchronous:
            return _submit_task(client, kind, body)
        return _run_sync(client, kind, body, timeout)

    return _document_batch(sources, submit, args, client, wait=asynchronous and not no_wait)


def _verify_invoice(args, client):
    body = _read_json(args.input)
    if not isinstance(body, dict):
        raise _argument("验真 JSON 必须是单张发票的字段对象。")
    invoice_type = body.get("type_key", "vat_electronic_invoice_new")
    if not isinstance(invoice_type, str) or invoice_type not in INVOICE_TYPES:
        raise _argument("type_key 须使用受支持的国内发票票种。")
    required = ("fpNumber", "fpDate", *INVOICE_TYPES[invoice_type])
    missing = [field for field in required if not isinstance(body.get(field), str) or not body[field].strip()]
    if missing:
        raise _argument("请按票种提供非空字符串字段 " + ", ".join(missing) + "。")
    if client.connect() != "cn":
        raise ApiError("UNSUPPORTED_REGION", "发票验真当前仅在中国区提供。")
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
        "unverifiable": ("INVOICE_UNVERIFIABLE", "未能完成查验，请查看原始验真提示。"),
        "unsupported": ("INVOICE_VERIFICATION_UNSUPPORTED", "当前发票不支持查验，请查看原始验真提示。"),
        "unknown": ("INVOICE_VERIFICATION_UNKNOWN", "无法判定验真结论，请查看原始验真结果。"),
    }
    if verification_status in failures:
        code, message = failures[verification_status]
        output.update(status="failed", error=_error(ApiError(code, message, retryable=False)))
    return output


def _workflow(args, client):
    template = args.template
    if template not in WORKFLOW_TEMPLATE_IDS:
        raise _argument("请选择受支持的工作流模板键。")
    sources = _inputs(args)
    if not sources:
        raise _argument("请为工作流提供至少一份材料。")
    no_wait = getattr(args, "no_wait", False)
    asynchronous = getattr(args, "async_mode", False) or no_wait
    timeout = _wait_seconds(args) if asynchronous and not no_wait else None
    client.connect()
    files = _parallel(sources, lambda source: _file_info(source, client, workflow=True), args)
    payload = {"application_id": WORKFLOW_TEMPLATE_IDS[template], "files": files}
    if not asynchronous:
        return _run_sync(client, "workflow", payload, getattr(args, "timeout", None))
    submitted = _submit_task(client, "workflow", payload)
    if no_wait:
        return submitted
    return _await_task(client, submitted["task_ref"], time.monotonic() + timeout, submitted)


def _query_refs(args):
    kind = getattr(args, "task_type", None)
    ids = getattr(args, "task_ids", ()) or ()
    path = getattr(args, "file", None)
    task_ref = getattr(args, "task_ref", None)
    run_id = getattr(args, "run_id", None)
    task_id = getattr(args, "task_id", None)
    task_kind = getattr(args, "task_kind", None)
    forms = (
        task_ref is not None, run_id is not None,
        task_id is not None or task_kind is not None,
        path is not None, bool(ids) or (kind is not None and path is None),
    )
    if sum(forms) != 1 or (any(forms[:3]) and kind is not None):
        raise _argument("任务标识只能选择一种：类型和 ID、--file、--task-ref、--run-id，或 --task-id 配合 --task-type。")
    if task_ref is not None:
        reference = _parse_json(task_ref)
        if not isinstance(reference, dict) or set(reference) != {"kind", "id"}:
            raise _argument("--task-ref 必须是只包含 kind 和 id 的 JSON 对象。")
        return [_validate_task(reference["kind"], reference["id"])]
    if run_id is not None:
        return [_validate_task("workflow", run_id)]
    if task_id is not None or task_kind is not None:
        if task_id is None or task_kind is None:
            raise _argument("--task-id 与 --task-type 必须同时提供。")
        return [_validate_task(task_kind, task_id)]
    if not path:
        refs = [_validate_task(kind, identifier) for identifier in ids]
    else:
        manifest = _read_json(path)
        if isinstance(manifest, dict) and isinstance(manifest.get("files"), list):
            entries = [item["task_ref"] for item in manifest["files"] if isinstance(item, dict) and "task_ref" in item]
        elif isinstance(manifest, dict) and isinstance(manifest.get("tasks"), list):
            entries = manifest["tasks"]
        else:
            entries = manifest if isinstance(manifest, list) else [manifest]
        refs = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("task_ref"), dict):
                entry = entry["task_ref"]
            if isinstance(entry, dict):
                task_kind = entry.get("kind") or kind
                task_id = entry.get("id") or entry.get("task_id") or entry.get("run_id")
            else:
                task_kind, task_id = kind, entry
            refs.append(_validate_task(task_kind, task_id))
    if not refs:
        raise _argument("未找到可查询的任务引用。")
    return refs


def _query(args, client):
    references = _query_refs(args)
    watch = getattr(args, "watch", False)
    timeout = _wait_seconds(args) if watch else None
    client.connect()
    deadline = time.monotonic() + timeout if watch else None

    def get(entry):
        index, reference = entry
        try:
            result = _await_task(client, reference, deadline) if watch else _query_task(client, reference)
        except ApiError as error:
            result = {"status": "failed", "task_ref": reference, "error": _error(error)}
        return {"index": index, **result}

    return _batch(_parallel(list(enumerate(references)), get, args))


def _cancel_task(client, reference):
    if reference["kind"] == "workflow":
        return {
            "action": "cancel", "status": "failed", "task_ref": reference,
            "error": _error(ApiError("TASK_CANCELLATION_UNSUPPORTED", "工作流仅支持查询。")),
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
        raise ApiError("INVALID_RESPONSE", "无法确认取消结果，请查询原任务确认状态。", acceptance_unknown=True)
    result = {"action": "cancel", "task_ref": reference, "data": data,
              "status": "succeeded" if data["cancelled"] else "failed"}
    if not data["cancelled"]:
        result["error"] = _error(ApiError(
            "TASK_NOT_CANCELLABLE", "任务已被领取、过期或结束，当前无法取消。"))
    return result


def _manage_tasks(args, client):
    if args.action == "query":
        return _query(args, client)
    if args.watch:
        raise _argument("取消任务不支持 --watch；取消后请使用原任务引用查询。")
    references = _query_refs(args)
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
                "message": "使用原任务引用查询实际状态。",
                "command": "adp task", "arguments": [reference["kind"], reference["id"]],
            }]
        return {"index": index, **result}

    return {"action": "cancel", **_batch(_parallel(list(enumerate(references)), cancel, args))}


def _feedback(args, client):
    content = _read_text(args.content_file).strip()
    if not 1 <= len(content) <= 1000:
        raise _argument("反馈正文须为 1–1000 个字符。")
    attachments = [_local_path(source) for source in (getattr(args, "attachment", ()) or ())]
    envelope = client.feedback(args.type, content, attachments,
                               allow_follow_up=not getattr(args, "no_follow_up", False))
    data = _data(envelope, submitted=True)
    if not isinstance(data.get("id"), str) or not data["id"].strip():
        raise ApiError("INVALID_RESPONSE", "未收到反馈编号，请保存摘要。", acceptance_unknown=True)
    return {"status": "succeeded", "data": data}


def _credit(client):
    data = client.request("GET", client.doc("/v1/user/payment"))
    return {"status": "succeeded", "data": data}


def _webhook(args, client):
    command = args.webhook_command
    if command == "get-config":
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
                raise _argument("Webhook 地址须为 HTTP(S) URL。")
            types = [item.strip() for item in args.event_types.split(",") if item.strip()]
            if not types:
                raise _argument("--event-types 至少需要一个事件。")
            body.update(webhook_url=url, event_types=types)
            app_ids = [item.strip() for item in (getattr(args, "app_id", None) or "").split(",") if item.strip()]
            if app_ids:
                body["app_id"] = app_ids
        if command == "log":
            for key in ("start_time", "end_time"):
                value = getattr(args, key, None)
                if value:
                    body[key] = value
        response = client.request("POST", client.doc("/v1/webhook/" + route), body)
    return {"status": "succeeded", "data": response.get("data", response)}


def execute(args, client):
    if args.command in ("parse", "extract", "classify"):
        return _documents(args, client)
    if args.command == "verify-invoice":
        return _verify_invoice(args, client)
    if args.command == "workflow":
        return _workflow(args, client)
    if args.command == "task":
        return _manage_tasks(args, client)
    if args.command == "query":
        return _query(args, client)
    if args.command == "feedback":
        return _feedback(args, client)
    if args.command == "credit":
        return _credit(client)
    if args.command == "webhook":
        return _webhook(args, client)
    raise _argument("未知业务命令。")
