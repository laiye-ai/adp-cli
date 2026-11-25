import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen

from . import SCHEMA_VERSION
from .client import ApiError


PACKAGE_DIR = Path(__file__).resolve().parents[1]
PACKAGE = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
REGISTRY = "https://registry.npmjs.org"
CHECK_INTERVAL = 24 * 60 * 60
CACHE_POLICY_VERSION = 1
SEMVER = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)


def version_key(version):
    match = SEMVER.fullmatch(version) if isinstance(version, str) else None
    if match is None:
        raise ValueError("Invalid package version")
    identifiers = (match[4] or "").split(".")
    if any(item.isdigit() and len(item) > 1 and item.startswith("0") for item in identifiers):
        raise ValueError("Invalid package version")
    prerelease = tuple(
        (0, int(item)) if item.isdigit() else (1, item)
        for item in identifiers
    )
    return (*map(int, match.group(1, 2, 3)), not match[4], prerelease)


def version_info():
    version = PACKAGE["version"]
    return {
        "version": version,
        "channel": "beta" if "-" in version.split("+", 1)[0] else "latest",
        "schema_version": SCHEMA_VERSION,
        "package": PACKAGE["name"],
    }


def check_update():
    current = version_info()
    channels = ["latest"] if current["channel"] == "latest" else ["latest", "beta"]
    candidates = []
    try:
        for channel in channels:
            url = f"{REGISTRY}/{quote(PACKAGE['name'], safe='')}/{channel}"
            try:
                with urlopen(url, timeout=8) as response:
                    release = json.load(response)
            except HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
            if release.get("name", PACKAGE["name"]) != PACKAGE["name"]:
                raise ValueError("Unexpected package name")
            version = release["version"]
            key = version_key(version)
            if current["channel"] == "latest" and not key[3]:
                continue
            candidates.append((key, channel, version))
        if not candidates:
            raise ValueError("No compatible published release")
        _, target_channel, latest = max(candidates, key=lambda candidate: (candidate[0], candidate[1] == "latest"))
        available = version_key(latest) > version_key(current["version"])
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ApiError("UPDATE_CHECK_FAILED", "Could not check compatible releases on the official npm registry.",
                       retryable=True) from exc
    return {**current, "latest_version": latest, "update_available": available,
            "target_channel": target_channel, "checked_channels": channels}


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


def global_installation(npm):
    result = subprocess.run(
        [*npm, "root", "-g"], check=True, capture_output=True, text=True, timeout=20,
        env=updater_env(),
    )
    directory = result.stdout.strip()
    if not directory or not Path(directory).is_absolute():
        raise ApiError("UPDATE_NOT_NPM_GLOBAL", "Could not locate the global npm installation.")
    expected = Path(directory) / PACKAGE["name"]
    try:
        matches = expected.is_dir() and expected.resolve() == PACKAGE_DIR.resolve()
        installed = json.loads((expected / "package.json").read_text(encoding="utf-8")) if matches else {}
        matches = (matches and isinstance(installed, dict) and installed.get("name") == PACKAGE["name"]
                   and installed.get("version") == PACKAGE["version"])
    except (OSError, ValueError, RuntimeError):
        matches = False
    if not matches:
        raise ApiError(
            "UPDATE_NOT_NPM_GLOBAL", "This CLI is not the active global npm installation.",
            fix="Install the CLI globally with npm before using adp update.",
        )
    # Resolve the parent too: an NVM prefix may itself be a junction on Windows.
    linked = expected.resolve() != expected.parent.resolve() / expected.name
    return expected, "source" if linked else "npm"


def perform_update(target_version):
    current_version = PACKAGE["version"]
    if target_version is not None:
        try:
            target_key = version_key(target_version)
        except ValueError as exc:
            raise ApiError("INVALID_ARGUMENT", "Enter an exact npm version, for example 2.0.0-beta.1.") from exc
        if target_key < version_key(current_version):
            raise ApiError("UPDATE_DOWNGRADE_BLOCKED", "The requested version is older than the installed CLI.",
                           fix="Choose the installed version or a newer release.")

    npm = npm_command()
    try:
        expected, _ = global_installation(npm)
        if target_version is None:
            release = check_update()
            if not release["update_available"]:
                return {"status": "succeeded", **release}
            target_version = release["latest_version"]
        if version_key(target_version) < version_key(current_version):
            raise ApiError("UPDATE_DOWNGRADE_BLOCKED", "The update would install an older CLI version.")
        # npm may replace our own directory. Do not hold that directory as its cwd.
        with tempfile.TemporaryDirectory(prefix="adp-cli-update-") as working_directory:
            subprocess.run(
                [*npm, "install", "-g", f"{PACKAGE['name']}@{target_version}", "--registry", REGISTRY],
                check=True, capture_output=True, text=True, timeout=180,
                env=updater_env(), cwd=working_directory,
            )
        installed = json.loads((expected / "package.json").read_text(encoding="utf-8"))
        if (not isinstance(installed, dict) or installed.get("name") != PACKAGE["name"]
                or installed.get("version") != target_version
                or expected.resolve() != expected.parent.resolve() / expected.name):
            raise ValueError("The installed package does not match the requested release")
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, RuntimeError) as exc:
        raise ApiError("UPDATE_FAILED", "npm could not install the requested ADP CLI release.") from exc
    return {"status": "succeeded", "version": installed["version"]}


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


def matching_cache(record):
    return (record.get("version") == PACKAGE["version"]
            and record.get("package_dir") == str(PACKAGE_DIR)
            and record.get("policy_version") == CACHE_POLICY_VERSION)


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
        previous = cached_state(path)
        if matching_cache(previous) and recent(previous):
            return 0
        record = {"last_attempt_at": time.time(), "version": PACKAGE["version"],
                  "package_dir": str(PACKAGE_DIR), "policy_version": CACHE_POLICY_VERSION}
        save_cache(path, record)
        try:
            _, installation = global_installation(npm_command())
            record.update(can_update=True, installation=installation)
            record.update(check_update())
        except (ApiError, subprocess.SubprocessError, OSError):
            save_cache(path, record)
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
    if not sys.stdout.isatty():
        return
    try:
        record = cached_state(cache_file())
        if matching_cache(record) and recent(record):
            if record.get("can_update") is True and record.get("update_available") is True:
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
