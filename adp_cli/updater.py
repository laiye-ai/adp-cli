import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

from .client import ApiError


PACKAGE_DIR = Path(__file__).resolve().parents[1]
PACKAGE = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
REGISTRY = "https://registry.npmjs.org"
CHECK_INTERVAL = 24 * 60 * 60
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?$"
)


def version_key(version):
    match = SEMVER.fullmatch(version)
    if match is None:
        raise ValueError("Invalid package version")
    prerelease = tuple(
        (0, int(item)) if item.isdigit() else (1, item)
        for item in (match[4] or "").split(".")
    )
    return (*map(int, match.group(1, 2, 3)), not match[4], prerelease)


def version_info():
    version = PACKAGE["version"]
    return {
        "version": version,
        "channel": "beta" if "-" in version.split("+", 1)[0] else "latest",
        "schema_version": version,
        "package": PACKAGE["name"],
    }


def check_update():
    current = version_info()
    url = f"{REGISTRY}/{quote(PACKAGE['name'], safe='')}/{current['channel']}"
    try:
        with urlopen(url, timeout=8) as response:
            latest = json.load(response)["version"]
        available = version_key(latest) > version_key(current["version"])
    except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
        raise ApiError("UPDATE_CHECK_FAILED", "Could not check the official npm release channel.",
                       retryable=True) from exc
    return {**current, "latest_version": latest, "update_available": available}


def npm_command():
    if os.name != "nt":
        npm = shutil.which("npm")
        if npm:
            return [npm]
    else:
        node = os.environ.get("ADP_CLI_NODE") or shutil.which("node.exe")
        if node:
            npm_cmd = shutil.which("npm.cmd")
            directories = [Path(node).parent]
            if npm_cmd:
                directories.append(Path(npm_cmd).parent)
            for directory in directories:
                cli = directory / "node_modules" / "npm" / "bin" / "npm-cli.js"
                if cli.is_file():
                    return [node, str(cli)]
    raise ApiError("NPM_NOT_FOUND", "npm is required to update this installation.")


def updater_env():
    return {key: value for key, value in os.environ.items()
            if key != "ADP_API_KEY" and not key.startswith("ADP_CLI_PROFILE_")}


def perform_update(target_version):
    if target_version is not None:
        try:
            version_key(target_version)
        except ValueError as exc:
            raise ApiError("INVALID_ARGUMENT", "Enter an exact npm version, for example 2.0.0-beta.1.") from exc

    npm = npm_command()
    try:
        global_root = subprocess.run(
            [*npm, "root", "-g"], check=True, capture_output=True, text=True, timeout=20,
            env=updater_env(),
        ).stdout.strip()
        expected = Path(global_root) / PACKAGE["name"]
        if not expected.is_dir() or expected.is_symlink() or expected.resolve() != PACKAGE_DIR:
            raise ApiError(
                "UPDATE_NOT_NPM_GLOBAL", "This installation uses the source preview or a local package.",
                fix="Use npm to install a released package or update the source checkout.",
            )
        if target_version is None:
            release = check_update()
            if not release["update_available"]:
                return {"status": "succeeded", **release}
            target_version = release["latest_version"]
        subprocess.run(
            [*npm, "install", "-g", f"{PACKAGE['name']}@{target_version}", "--registry", REGISTRY],
            check=True, capture_output=True, text=True, timeout=180,
            env=updater_env(),
        )
        installed = json.loads((expected / "package.json").read_text(encoding="utf-8"))["version"]
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
        raise ApiError("UPDATE_FAILED", "npm could not install the requested ADP CLI release.") from exc
    return {"status": "succeeded", "version": installed}


def cache_file():
    return Path.home() / ".adp" / f"cli_update_v2_{version_info()['channel']}.json"


def cached_state(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def recent(record):
    attempt = record.get("last_attempt_at")
    return isinstance(attempt, (int, float)) and 0 <= time.time() - attempt < CHECK_INTERVAL


def save_cache(path, record):
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps(record), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run_background_check():
    path = cache_file()
    lock = path.with_suffix(".lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if lock.exists() and time.time() - lock.stat().st_mtime > 60:
            lock.unlink(missing_ok=True)
        lock_fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return 0

    try:
        os.close(lock_fd)
        if recent(cached_state(path)):
            return 0
        record = {"last_attempt_at": time.time()}
        save_cache(path, record)
        try:
            record.update(check_update())
        except ApiError:
            return 0
        save_cache(path, record)
    except OSError:
        pass
    finally:
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


def maybe_check_update():
    if not sys.stdout.isatty() or PACKAGE_DIR.parent.name != "@laiye-adp":
        return
    try:
        record = cached_state(cache_file())
        if recent(record):
            if record.get("version") == version_info()["version"] and record.get("update_available") is True:
                return record.get("latest_version")
            return None
        windows_flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS if os.name == "nt" else 0
        subprocess.Popen(
            [sys.executable, "-m", "adp_cli", "_update-worker"],
            cwd=PACKAGE_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=windows_flags, start_new_session=os.name != "nt",
            env=updater_env(),
        )
    except OSError:
        pass
