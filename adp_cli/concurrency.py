"""Best-effort account limits, isolated by credential and execution target."""

import hashlib
import json
import math
from pathlib import Path
import tempfile
import threading
import time


CACHE_SECONDS = 24 * 60 * 60
MAX_CONCURRENCY = 10_000
MAX_CACHE_BYTES = 4096


def positive_limit(value):
    # bool is an int subclass; fractional or excessively large values are not limits.
    return value if type(value) is int and 1 <= value <= MAX_CONCURRENCY else None


def response_limit(response):
    if not isinstance(response, dict) or ("code" in response and response["code"] != "success"):
        return None
    if "concurrency" in response:
        return positive_limit(response["concurrency"])
    data = response.get("data")
    return positive_limit(data.get("concurrency")) if isinstance(data, dict) else None


class AccountConcurrencyCache:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._lock = threading.Lock()
        self._resolved = {}

    @staticmethod
    def scope(api_key, origin, tenant):
        credential = hashlib.sha256(api_key.encode()).hexdigest()
        identity = json.dumps([credential, origin, tenant], separators=(",", ":"))
        return hashlib.sha256(identity.encode()).hexdigest()

    def _read(self, scope, now):
        try:
            with (self.directory / (scope + ".json")).open(encoding="utf-8") as stream:
                text = stream.read(MAX_CACHE_BYTES + 1)
            if len(text.encode("utf-8")) > MAX_CACHE_BYTES:
                return None
            record = json.loads(text)
            if not isinstance(record, dict) or record.get("scope") != scope:
                return None
            limit = positive_limit(record.get("concurrency"))
            saved_at = record.get("saved_at")
            if (limit is None or type(saved_at) not in (int, float) or not math.isfinite(saved_at)
                    or not 0 <= saved_at <= now):
                return None
            return limit, now - saved_at < CACHE_SECONDS
        except (OSError, ValueError, TypeError, OverflowError):
            return None

    def _write(self, scope, limit, now):
        temporary = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory,
                                             delete=False, newline="\n") as stream:
                temporary = Path(stream.name)
                json.dump({"scope": scope, "concurrency": limit, "saved_at": now}, stream)
                stream.write("\n")
            temporary.replace(self.directory / (scope + ".json"))
        except OSError:
            pass
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def get(self, api_key, origin, tenant, fetch):
        scope = self.scope(api_key, origin, tenant)
        with self._lock:
            if scope in self._resolved:
                return self._resolved[scope]
            now = time.time()
            cached = self._read(scope, now)
            if cached is not None and cached[1]:
                limit = cached[0]
            else:
                limit = response_limit(fetch())
                if limit is not None:
                    self._write(scope, limit, time.time())
                else:
                    limit = cached[0] if cached is not None else 1
            self._resolved[scope] = limit
            return limit
