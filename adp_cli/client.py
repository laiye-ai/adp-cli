"""HTTP transport and shared ADP CLI connection settings."""

import hashlib
import json
import mimetypes
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .concurrency import AccountConcurrencyCache


HOSTS = {"cn": "https://adp.laiye.com", "global": "https://adp-global.laiye.com"}
REGIONS = {origin: region for region, origin in HOSTS.items()}
PROBE = "/v1/webhook/events"
PROFILE_PREFIX = "ADP_CLI_PROFILE_"
DEFAULT_UTM_SOURCE = "cli_v2"
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
TENANT_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
INSUFFICIENT_CREDITS = re.compile(r"积分(?:余额)?不足|insufficient\s+credits?\b", re.I)
DETAIL_FIXES = {
    "APPLICATION_NOT_AVAILABLE": "Check the application ID, region, and account access.",
    "FILE_SOURCE_REQUIRED": "Provide an accessible URL or a readable local file.",
    "TASK_NOT_AVAILABLE": "Check the original task ID, region, tenant, and task type.",
    "WORKFLOW_INPUT_INVALID": "Check the workflow's input files and parameters.",
    "WORKFLOW_RUNTIME_INPUT_INVALID": "Check the workflow's input files and parameters.",
    "WORKFLOW_TEST_INPUT_REQUIRED": "Supply the files required by the workflow.",
}
PUBLIC_ERROR_CODES = set(DETAIL_FIXES) | {
    "failed", "http_server_error", "invalid_params", "not_exists", "permission_denied", "server_error", "timeout",
}


class ApiError(Exception):
    def __init__(self, code, message, *, http_status=None, fix=None, retryable=False,
                 acceptance_unknown=False, retry_after=None, api_code=None, action_url=None,
                 missing_accessor=False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.fix = fix
        self.retryable = retryable
        self.acceptance_unknown = acceptance_unknown
        self.retry_after = retry_after
        self.api_code = api_code
        self.action_url = action_url
        self.missing_accessor = missing_accessor

    def as_dict(self):
        result = {"code": self.code, "message": self.message, "retryable": self.retryable}
        for name in ("http_status", "fix", "retry_after", "api_code", "action_url"):
            value = getattr(self, name)
            if value is not None:
                result[name] = value
        if self.acceptance_unknown:
            result["acceptance_unknown"] = True
        return result


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_origin(value):
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or port == 0 or parsed.username is not None
                or parsed.password is not None or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                or any(character.isspace() or ord(character) < 32 for character in value)
                or "\\" in value):
            raise ValueError
        host = parsed.hostname.encode("idna").decode("ascii")
        if ":" in host:
            host = f"[{host}]"
        port_suffix = f":{port}" if port and port != {"http": 80, "https": 443}[parsed.scheme] else ""
        return f"{parsed.scheme}://{host}{port_suffix}"
    except ValueError:
        raise ApiError("INVALID_CONFIG", "Set the ADP base URL to an HTTP(S) origin.") from None


def validate_region(region):
    if region and region not in HOSTS:
        raise ApiError("INVALID_CONFIG", "Set the region to cn or global.")
    return region


def validate_language(lang):
    if lang not in {"zh", "en"}:
        raise ApiError("INVALID_CONFIG", "Set the language to zh or en.")
    return lang


def validate_tenant(tenant):
    if not TENANT_PATTERN.fullmatch(tenant):
        raise ApiError("INVALID_CONFIG", "Use a valid ADP tenant name.")
    return tenant


def validate_utm_source(value):
    value = value.strip()
    if not value or not value.isascii() or not value.isprintable():
        raise ApiError("INVALID_CONFIG", "Use a nonempty printable ASCII label for utm_source.")
    return value


def user_home(environ):
    return Path(environ.get("USERPROFILE") or environ.get("HOME") or Path.home())


def dictionary(value):
    return value if isinstance(value, dict) else {}


def retry_after_seconds(value):
    if not value:
        return None
    if value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:
            return None
    try:
        parsed = parsedate_to_datetime(value)
        return max(0, parsed.timestamp() - time.time()) if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


class Client:
    def __init__(self, base_url=None, region=None, tenant=None, lang=None, *, utm_source=None, environ=None):
        self._env = os.environ if environ is None else environ
        env = self._env
        profile_lang = env.get(f"{PROFILE_PREFIX}LANG", "")
        profile_metadata_invalid = bool(profile_lang and profile_lang not in {"zh", "en"})
        self.lang = (validate_language(lang) if lang is not None else
                     env.get("ADP_LANG") or env.get("ADP_ACCEPT_LANGUAGE")
                     or (profile_lang if not profile_metadata_invalid else "") or "zh")
        self.utm_source = validate_utm_source(
            env.get("ADP_UTM_SOURCE", "").strip()
            or utm_source
            or env.get(f"{PROFILE_PREFIX}UTM_SOURCE", "").strip()
            or env.get("API_SOURCE", "").strip()
            or DEFAULT_UTM_SOURCE
        )
        explicit_region = validate_region(region if region is not None else
                                          (None if base_url else env.get("ADP_REGION", "").strip()))
        explicit_origin = normalize_origin(base_url if base_url is not None else
                                           (None if region else env.get("ADP_API_BASE_URL", "").strip()
                                            or env.get("ADP_BASE_URL", "").strip()))
        explicit_tenant = tenant or env.get("ADP_TENANT_NAME", "").strip()
        env_key = env.get("ADP_API_KEY", "").strip()
        profile_key = env.get(f"{PROFILE_PREFIX}API_KEY", "").strip()
        profile_target_invalid = profile_metadata_invalid
        try:
            profile_origin = normalize_origin(env.get(f"{PROFILE_PREFIX}BASE_URL", ""))
        except ApiError:
            profile_target_invalid = True
            profile_origin = None
        profile_tenant = env.get(f"{PROFILE_PREFIX}TENANT", "")
        if profile_tenant and not TENANT_PATTERN.fullmatch(profile_tenant):
            profile_target_invalid = True
            profile_tenant = ""
        profile_region = env.get(f"{PROFILE_PREFIX}REGION", "")
        if (profile_region and profile_region not in HOSTS
                or profile_region and profile_origin in REGIONS and REGIONS[profile_origin] != profile_region):
            profile_target_invalid = True
            profile_region = ""
        use_profile_target = not profile_target_invalid and (not env_key or not profile_key or env_key == profile_key)
        self.tenant = validate_tenant(explicit_tenant or (profile_tenant if use_profile_target else "") or "laiye")
        self._key = env_key or profile_key
        self._source = "environment" if env_key else "profile" if profile_key else None
        self._profile_error = (bool(env.get(f"{PROFILE_PREFIX}ERROR")) or profile_target_invalid) and not env_key
        target_origin = explicit_origin or HOSTS.get(explicit_region)
        self.base_url = target_origin or (profile_origin if use_profile_target else None)
        self.region = (REGIONS.get(self.base_url) or explicit_region
                       or (profile_region if use_profile_target and self.base_url == profile_origin else None) or None)
        if explicit_region and explicit_origin in REGIONS and REGIONS[explicit_origin] != explicit_region:
            raise ApiError("INVALID_CONFIG", "The explicit ADP region and base URL do not match.")
        self._profile_mismatch = self._source == "profile" and (
            (profile_origin and target_origin and profile_origin != target_origin)
            or (profile_tenant and explicit_tenant and profile_tenant != explicit_tenant)
        )
        self._cache_path = user_home(env) / ".adp" / "cli-v2-region.json"
        self._concurrency_cache = AccountConcurrencyCache(user_home(env) / ".adp" / "cli-v2-concurrency")
        self._lock = threading.Lock()
        self._probe_origin = None
        if not self.base_url and self._key and self.tenant == "laiye":
            cached = self._cached_region()
            if cached:
                self.region = cached
                self.base_url = HOSTS[cached]

    def _cached_region(self):
        try:
            with self._cache_path.open(encoding="utf-8") as stream:
                record = dictionary(json.load(stream))
            if (record.get("key_hash") == hashlib.sha256(self._key.encode()).hexdigest()
                    and 0 <= time.time() - record["saved_at"] < 86400 and record["region"] in HOSTS):
                return record["region"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def _cache_region(self):
        temporary = None
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._cache_path.parent,
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"key_hash": hashlib.sha256(self._key.encode()).hexdigest(),
                           "saved_at": time.time(), "region": self.region}, stream)
            temporary.replace(self._cache_path)
        except OSError:
            if temporary:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def _portal(self, origin=None):
        return HOSTS.get(REGIONS.get(origin or self.base_url) or self.region or "cn", HOSTS["cn"])

    def _credential_error(self, code, *, origin=None, **details):
        key_query = urlencode({"from": "getkey", "utm_source": self.utm_source})
        key_url = f"{self._portal(origin)}?{key_query}"
        if code == "MISSING_API_KEY":
            message = "ADP API Key is missing."
            fix = "Get an API Key in the intended region and run adp config set or set ADP_API_KEY."
        else:
            message = "ADP rejected the API Key."
            fix = "Check the API Key and the region where it was issued."
        return ApiError(code, message, fix=fix, action_url=key_url, **details)

    def connect(self):
        """Resolve the execution target once. Help can read region without connecting."""
        if self._profile_mismatch:
            raise ApiError("CLI_CREDENTIAL_TARGET_MISMATCH", "The target does not match the saved credential.",
                           fix="Select the saved target or supply the intended target's ADP_API_KEY.")
        if self._profile_error:
            raise ApiError("CLI_CREDENTIALS_UNAVAILABLE", "Could not read the saved ADP credential.",
                           fix="Set ADP_API_KEY, or repair the local profile with adp config.")
        if not self._key:
            raise self._credential_error("MISSING_API_KEY")
        if not self._key.isascii() or any(ord(character) < 33 or ord(character) == 127 for character in self._key):
            raise ApiError("INVALID_CONFIG", "The API Key has invalid characters.")
        if self.base_url:
            return self.region
        if self.tenant != "laiye":
            raise ApiError("INVALID_CONFIG", "Supply the ADP service address for this tenant.")
        with self._lock:
            if self.base_url:
                return self.region
            for region, origin in HOSTS.items():
                try:
                    self._probe(origin)
                except ApiError as exc:
                    if region == "cn" and exc.missing_accessor:
                        continue
                    raise
                self.region = region
                self.base_url = origin
                self._cache_region()
                return region

    def _probe(self, origin):
        result = self._request_at(origin, self.doc(PROBE), "GET", timeout=5)
        if result.get("code") != "success" or not isinstance(dictionary(result.get("data")).get("events"), list):
            raise ApiError("REGION_DISCOVERY_FAILED", "The service did not confirm its ADP region.",
                           fix="Check the service address, API Key, and tenant or set the region explicitly.")
        self._probe_origin = origin

    def check_connection(self):
        self.connect()
        if self._probe_origin != self.base_url:
            self._probe(self.base_url)
        return {"region": self.region, "api_base_url": self.base_url, "tenant": self.tenant,
                "reachable": True, "authenticated": True}

    def get_concurrency_limit(self):
        self.connect()

        def fetch():
            try:
                return self.request("GET", self.doc("/v1/user/payment"), timeout=5)
            except ApiError:
                # Account metadata must not prevent an otherwise permitted document call.
                return None

        return self._concurrency_cache.get(self._key, self.base_url, self.tenant, fetch)

    def doc(self, path):
        return f"/open/agentic_doc_processor/{self.tenant}{path}"

    def workflow(self, path):
        return f"/open/agentic_engine/{self.tenant}{path}"

    def request(self, method, path, body=None, *, params=None, timeout=None):
        self.connect()
        payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if body is not None else None
        if params:
            path += f"?{urlencode(params, doseq=True)}"
        return self._request_at(self.base_url, path, method, payload,
                                {"Content-Type": "application/json"} if payload is not None else None,
                                timeout=timeout)

    def _request_at(self, origin, path, method, payload=None, headers=None, *, timeout=None):
        parsed = urlsplit(path)
        if (parsed.netloc or parsed.scheme or parsed.fragment or "\\" in parsed.path
                or not parsed.path.startswith((self.doc("/"), self.workflow("/")))
                or {"..", "."}.intersection(parsed.path.split("/"))):
            raise ApiError("INVALID_REQUEST_PATH", "Invalid ADP request path.")
        request_headers = {"Accept": "application/json", "Accept-Language": self.lang,
                           "X-API-KEY": self._key, "X-Api-Source": self.utm_source, **(headers or {})}
        query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True) if key != "utm_source"]
        query.append(("utm_source", self.utm_source))
        url = origin + parsed._replace(query=urlencode(query)).geturl()
        request = Request(url, data=payload, headers=request_headers, method=method)
        try:
            try:
                default_timeout = 45 if method == "GET" else 300
                response = build_opener(NoRedirects()).open(request, timeout=default_timeout if timeout is None else timeout)
            except HTTPError as exc:
                response = exc
            with response:
                status = response.getcode()
                retry_after = retry_after_seconds(response.headers.get("Retry-After"))
                raw = response.read()
        except (TimeoutError, URLError, OSError, HTTPException) as exc:
            timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
            message = "The ADP request timed out." if timed_out else "Could not reach ADP."
            raise ApiError("REQUEST_TIMEOUT" if timed_out else "NETWORK_ERROR", message,
                           fix="Check the network and service address.", retryable=method == "GET",
                           acceptance_unknown=method != "GET") from None
        except (ValueError, UnicodeEncodeError):
            raise ApiError("INVALID_CONFIG", "Check the service address, language, and request headers.") from None
        try:
            decoded = json.loads(raw)
        except (ValueError, UnicodeError):
            decoded = None
        result = dictionary(decoded)
        accepted = isinstance(decoded, dict) and result.get("error") is None and (
            result.get("code") in ("success", 200) or
            (parsed.path == self.doc("/v1/user/payment") and status == 200
             and "code" not in result and "remaining_credits" in result)
        )
        if 200 <= status < 300 and accepted:
            return result
        if 200 <= status < 300 and not isinstance(decoded, dict):
            raise ApiError("INVALID_RESPONSE", "ADP did not return a valid JSON object.", http_status=status,
                           acceptance_unknown=method != "GET")
        if status == 404 and result.get("detail") == "Not Found" and parsed.path in {
            self.doc("/v1/app-catalog"), self.doc("/v1/app-manage/create"),
            self.doc("/v1/app-catalog/detail"), self.doc("/v1/app-catalog/extraction/update"),
            self.doc("/v1/app-catalog/extraction/delete"),
        }:
            message = (f"ADP returned 404 for {parsed.path}. Check the service address, tenant and application API version."
                       if self.lang.lower().startswith("en") else
                       f"ADP 在 {parsed.path} 返回了 404。请核对服务地址、租户以及部署版本支持的应用管理接口。")
            raise ApiError("RESOURCE_NOT_FOUND", message, http_status=status)
        raise self._response_error(status, result, method, origin, retry_after)

    def _response_error(self, status, result, method, origin, retry_after):
        missing = status == 404 and result.get("detail") == "Accessor not found"
        if status == 401 or missing:
            return self._credential_error("INVALID_API_KEY", origin=origin, http_status=status, missing_accessor=missing)
        nested = dictionary(result.get("error"))
        nested_code = nested.get("code")
        public_code = result.get("code")
        api_code = nested_code if isinstance(nested_code, str) and nested_code in PUBLIC_ERROR_CODES else public_code
        if not (type(api_code) is int or isinstance(api_code, str) and api_code in PUBLIC_ERROR_CODES):
            api_code = None
        if no_credits(result):
            return self._credit_error(origin, http_status=status, api_code=api_code)
        code = {
            403: "PERMISSION_DENIED", 404: "RESOURCE_NOT_FOUND", 409: "CONFLICT",
            422: "INVALID_INPUT", 429: "RATE_LIMITED",
        }.get(status, "ADP_API_ERROR")
        fix = DETAIL_FIXES.get(api_code)
        if fix:
            code = api_code
        if status == 429:
            fix = "Reduce request frequency and retry after the service's wait period."
        if 200 <= status < 300:
            message = next((value for value in (result.get("tips"), result.get("message"))
                            if isinstance(value, str) and value.strip()), None)
            if message is None:
                message = "ADP returned a business error." if self.lang.lower().startswith("en") else "ADP 返回业务错误。"
        else:
            message = f"ADP request failed (HTTP {status})."
        return ApiError(code, message, http_status=status, api_code=api_code,
                        fix=fix, retryable=method == "GET" and status in RETRY_STATUSES and nested.get("retryable") is not False,
                        retry_after=retry_after,
                        acceptance_unknown=method != "GET" and (status == 408 or status >= 500 or api_code == "timeout"
                                                                or (200 <= status < 300 and api_code is None)))

    def _credit_error(self, origin=None, **details):
        return ApiError("INSUFFICIENT_CREDITS", "ADP credits are insufficient.", action_url=self._portal(origin),
                        fix="Add credits in the same region before submitting another task.", **details)

    def task_failure(self, result):
        return self._credit_error() if no_credits(result) else None

    def upload(self, path):
        result = self._multipart(self.workflow("/files/upload"), {"sharing_scope": "user"}, [("chunk", path)])
        data = dictionary(result.get("data"))
        if not isinstance(data.get("download_url"), str) or not data["download_url"].strip():
            raise ApiError("INVALID_RESPONSE", "ADP did not return a download address for the uploaded file.")
        return data

    def feedback(self, feedback_type, content, attachments=(), allow_follow_up=True):
        self.connect()
        if self._key in content:
            raise ApiError("CREDENTIAL_IN_FEEDBACK", "Remove the API Key from the feedback before submitting.")
        fields = {"feedback_type": feedback_type, "content": content,
                  "allow_follow_up": "true" if allow_follow_up else "false"}
        return self._multipart(self.doc("/user-feedback"), fields,
                               [("attachments", path) for path in attachments], max_file_bytes=50 * 1024 * 1024)

    def _multipart(self, path, fields, files, *, max_file_bytes=None):
        self.connect()
        boundary = "adp-" + uuid.uuid4().hex
        with ExitStack() as stack:
            parts = []
            for name, value in fields.items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
            for name, local_path in files:
                file_path = Path(local_path)
                try:
                    if not file_path.is_file():
                        raise OSError
                    stream = stack.enter_context(file_path.open("rb"))
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
                        raise OSError
                except OSError:
                    raise ApiError("INVALID_LOCAL_FILE", "Provide a readable nonempty local file.") from None
                if max_file_bytes is not None and info.st_size > max_file_bytes:
                    raise ApiError("ATTACHMENT_TOO_LARGE", "A feedback attachment exceeds the allowed size.")
                filename = re.sub(r'[\r\n"\\]', "_", file_path.name)
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                parts.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                              f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode(),
                              (stream, info.st_size), b"\r\n"))
            parts.append(f"--{boundary}--\r\n".encode())
            length = sum(part[1] if isinstance(part, tuple) else len(part) for part in parts)
            headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(length)}
            return self._request_at(self.base_url, path, "POST", stream_parts(parts), headers)

    def config_summary(self):
        result = {"configured": bool(self._key), "api_key_masked": "********" if self._key else "",
                  "region": self.region, "api_base_url": self.base_url,
                  "tenant": self.tenant, "credential_source": self._source, "utm_source": self.utm_source,
                  "lang": self.lang}
        if self._profile_error:
            result["profile_error"] = "CLI_CREDENTIALS_UNAVAILABLE"
        return result

    def save_profile(self, *, api_key=None, base_url=None, region=None, tenant=None, utm_source=None, lang=None):
        metadata = {}
        if utm_source is not None:
            utm_source = validate_utm_source(utm_source)
            metadata["utm_source"] = utm_source
        if lang is not None:
            metadata["lang"] = validate_language(lang)
        if metadata and api_key is None and base_url is None and region is None and tenant is None:
            self._profile_helper("--profile-write", metadata)
            return {"saved": True, **metadata}
        if api_key is not None:
            api_key = api_key.strip()
            if not api_key or not api_key.isascii() or any(ord(char) < 33 or ord(char) == 127 for char in api_key):
                raise ApiError("INVALID_CONFIG", "Provide a nonempty valid API Key.")
        selected_region = validate_region(region or None)
        selected_origin = normalize_origin(base_url) or HOSTS.get(selected_region)
        if selected_region and selected_origin in REGIONS and REGIONS[selected_origin] != selected_region:
            raise ApiError("INVALID_CONFIG", "The explicit ADP region and base URL do not match.")
        selected_tenant = validate_tenant(tenant or self.tenant)
        if selected_origin is None:
            if api_key is None or api_key == self._key:
                if api_key and self.base_url is None:
                    self.connect()
                selected_origin = self.base_url
            else:
                candidate = Client(tenant=selected_tenant, utm_source=self.utm_source,
                                   environ={**self._env, "ADP_API_KEY": api_key})
                candidate.connect()
                selected_origin = candidate.base_url
        selected_region = (REGIONS.get(selected_origin) or selected_region
                           or (self.region if selected_origin == self.base_url else None))
        profile = {"tenant_name": selected_tenant, **metadata}
        if selected_origin is not None:
            profile["api_base_url"] = selected_origin
        if selected_region is not None:
            profile["region"] = selected_region
        if api_key is not None:
            profile["api_key"] = api_key
        self._profile_helper("--profile-write", profile)
        return {"saved": True, "api_base_url": selected_origin, "region": selected_region,
                "tenant": selected_tenant, "utm_source": utm_source or self.utm_source, "lang": lang or self.lang}

    def clear_profile(self):
        self._profile_helper("--profile-clear", {})
        return {"cleared": True}

    def _profile_helper(self, action, body):
        node = self._env.get("ADP_CLI_NODE") or "node"
        script = Path(__file__).resolve().parents[1] / "bin" / "adp.cjs"
        safe_env = {name: value for name, value in self._env.items()
                    if not name.startswith(PROFILE_PREFIX) and name != "ADP_API_KEY"}
        try:
            result = subprocess.run([node, str(script), action], input=json.dumps(body).encode(),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, env=safe_env)
        except (OSError, subprocess.TimeoutExpired):
            raise ApiError("CLI_CREDENTIALS_UNAVAILABLE", "Could not open the local ADP credential store.") from None
        if result.returncode != 0:
            raise ApiError("CLI_CREDENTIALS_UNAVAILABLE", "Could not update the local ADP credential store.",
                           fix="Check access to the operating system user's .adp directory.")


def stream_parts(parts):
    for part in parts:
        if isinstance(part, bytes):
            yield part
            continue
        stream, remaining = part
        while remaining > 0:
            chunk = stream.read(min(remaining, 64 * 1024))
            if not chunk:
                raise OSError("File changed during upload")
            remaining -= len(chunk)
            yield chunk


def no_credits(result):
    data = dictionary(result.get("data"))
    messages = (result.get("detail"), result.get("message"), result.get("tips"), data.get("message"),
                data.get("error"), dictionary(result.get("error")).get("message"),
                dictionary(data.get("error")).get("message"))
    return any(isinstance(value, str) and INSUFFICIENT_CREDITS.search(value) for value in messages)
