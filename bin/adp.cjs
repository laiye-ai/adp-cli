#!/usr/bin/env node
"use strict";

const { createCipheriv, createDecipheriv, randomBytes } = require("node:crypto");
const fs = require("node:fs");
const { homedir } = require("node:os");
const { dirname, isAbsolute, join } = require("node:path");
const { spawnSync } = require("node:child_process");

const profilePrefix = "ADP_CLI_PROFILE_";
const profileLimit = 64 * 1024;
const runtimeMissing = 125;
const packageDir = dirname(__dirname);
const decoder = new TextDecoder("utf-8", { fatal: true });

function profilePaths() {
  const home = process.env.USERPROFILE || process.env.HOME || homedir();
  if (!isAbsolute(home)) throw new Error("Invalid profile directory");
  const directory = join(home, ".adp");
  return { directory, config: join(directory, "config.json"), key: join(directory, "key.enc") };
}

function profileFile(path, limit) {
  let fd;
  try {
    fd = fs.openSync(path, fs.constants.O_RDONLY | (fs.constants.O_NONBLOCK ?? 0));
    const info = fs.fstatSync(fd);
    if (!info.isFile() || info.size > limit) throw new Error("Invalid ADP profile file");
    const buffer = Buffer.alloc(limit + 1);
    let offset = 0;
    while (offset < buffer.length) {
      const count = fs.readSync(fd, buffer, offset, buffer.length - offset, null);
      if (!count) return buffer.subarray(0, offset);
      offset += count;
    }
    buffer.fill(0);
    throw new Error("ADP profile file exceeds its size limit");
  } catch (error) {
    if (error.code === "ENOENT") return undefined;
    throw error;
  } finally {
    if (fd !== undefined) fs.closeSync(fd);
  }
}

function profileObject(path) {
  const data = profileFile(path, profileLimit);
  if (!data) return {};
  try {
    const result = JSON.parse(decoder.decode(data));
    if (!result || typeof result !== "object" || Array.isArray(result)) throw new Error("Invalid ADP profile");
    return result;
  } finally {
    data.fill(0);
  }
}

function readProfile() {
  const paths = profilePaths();
  const config = profileObject(paths.config);
  const sealed = config.api_key;
  if ((config.api_base_url !== undefined && typeof config.api_base_url !== "string")
      || (config.tenant_name !== undefined && typeof config.tenant_name !== "string")
      || (config.utm_source !== undefined && typeof config.utm_source !== "string")
      || (config.region !== undefined && !["cn", "global"].includes(config.region))
      || (config.lang !== undefined && !["zh", "en"].includes(config.lang))) {
    throw new Error("Invalid profile metadata");
  }
  const profile = { BASE_URL: config.api_base_url, TENANT: config.tenant_name, UTM_SOURCE: config.utm_source,
    REGION: config.region, LANG: config.lang };
  if (sealed === undefined || sealed === "") return profile;
  if (typeof sealed !== "string" || !/^(?:[0-9a-f]{2}){29,}$/i.test(sealed)) {
    throw new Error("Invalid credential data");
  }
  const key = readEncryptionKey(paths.key);
  if (!key) throw new Error("Missing credential encryption key");
  let bytes;
  let first;
  let last;
  let plaintext;
  try {
    bytes = Buffer.from(sealed, "hex");
    const tagOffset = bytes.length - 16;
    const decipher = createDecipheriv("aes-256-gcm", key, bytes.subarray(0, 12), { authTagLength: 16 });
    decipher.setAuthTag(bytes.subarray(tagOffset));
    first = decipher.update(bytes.subarray(12, tagOffset));
    last = decipher.final();
    plaintext = Buffer.concat([first, last]);
    profile.API_KEY = decoder.decode(plaintext).trim();
    return profile;
  } finally {
    [key, bytes, first, last, plaintext].forEach(buffer => buffer?.fill(0));
  }
}

function readEncryptionKey(path) {
  const key = profileFile(path, 32);
  if (key && key.length !== 32) {
    key.fill(0);
    throw new Error("Invalid credential encryption key");
  }
  return key;
}

function encryptionKey(path) {
  const existing = readEncryptionKey(path);
  if (existing) return existing;
  const key = randomBytes(32);
  try {
    fs.writeFileSync(path, key, { flag: "wx", mode: 0o600 });
    return key;
  } catch (error) {
    key.fill(0);
    if (error.code === "EEXIST") {
      const concurrent = readEncryptionKey(path);
      if (concurrent) return concurrent;
    }
    throw error;
  }
}

function protect(key, secret) {
  const nonce = randomBytes(12);
  const plaintext = Buffer.from(secret, "utf-8");
  try {
    const cipher = createCipheriv("aes-256-gcm", key, nonce);
    // The existing CLI and stdio MCP share this on-disk representation.
    return Buffer.concat([nonce, cipher.update(plaintext), cipher.final(), cipher.getAuthTag()]).toString("hex");
  } finally {
    plaintext.fill(0);
    key.fill(0);
  }
}

function writeProfile() {
  const data = fs.readFileSync(0);
  let fields;
  try {
    if (data.length > profileLimit) throw new Error("Profile update exceeds the size limit");
    fields = JSON.parse(decoder.decode(data));
  } finally {
    data.fill(0);
  }
  if (!fields || typeof fields !== "object" || Array.isArray(fields)) throw new Error("Invalid profile update");
  if (Object.keys(fields).some(name => !["api_key", "api_base_url", "tenant_name", "utm_source", "region", "lang"].includes(name)
      || typeof fields[name] !== "string" || !fields[name])) throw new Error("Invalid profile field");
  if ((fields.region !== undefined && !["cn", "global"].includes(fields.region))
      || (fields.lang !== undefined && !["zh", "en"].includes(fields.lang))) throw new Error("Invalid profile metadata");
  const paths = profilePaths();
  fs.mkdirSync(paths.directory, { recursive: true, mode: 0o700 });
  const config = profileObject(paths.config);
  if (fields.api_key) config.api_key = protect(encryptionKey(paths.key), fields.api_key);
  // Region belongs to its API target. Never reuse a custom target's region after changing that target.
  if (fields.api_base_url && fields.api_base_url !== config.api_base_url && fields.region === undefined) delete config.region;
  if (fields.api_base_url) config.api_base_url = fields.api_base_url;
  if (fields.tenant_name) config.tenant_name = fields.tenant_name;
  if (fields.utm_source) config.utm_source = fields.utm_source;
  if (fields.region) config.region = fields.region;
  if (fields.lang) config.lang = fields.lang;
  const temporary = join(paths.directory, `config-${randomBytes(10).toString("hex")}.tmp`);
  try {
    fs.writeFileSync(temporary, `${JSON.stringify(config, null, 2)}\n`, { flag: "wx", mode: 0o600 });
    fs.renameSync(temporary, paths.config);
  } finally {
    fs.rmSync(temporary, { force: true });
  }
}

function clearProfile() {
  const { config, key, directory } = profilePaths();
  for (const path of [config, key, join(directory, "cli-v2-region.json")]) fs.rmSync(path, { force: true });
}

function pythonEnvironment() {
  const env = { ...process.env, PYTHONUTF8: "1", ADP_CLI_NODE: process.execPath, ADP_CLI_PACKAGE_DIR: packageDir };
  for (const name of Object.keys(env)) {
    if (name.toUpperCase().startsWith(profilePrefix)) delete env[name];
  }
  try {
    for (const [name, value] of Object.entries(readProfile())) {
      if (value) env[profilePrefix + name] = value;
    }
  } catch {
    env[`${profilePrefix}ERROR`] = "1";
  }
  return env;
}

function launch(args) {
  const env = pythonEnvironment();
  const launcher = [
    "import runpy, sys",
    `if sys.version_info < (3, 10): sys.exit(${runtimeMissing})`,
    "sys.path.insert(0, sys.argv.pop(1))",
    'runpy.run_module("adp_cli", run_name="__main__", alter_sys=True)',
  ].join("\n");
  const configured = process.env.ADP_PYTHON?.trim();
  const windows = process.platform === "win32";
  const candidates = configured ? [[configured, []]] : windows
    ? [["py", ["-3"]], ["python", []], ["python3", []]]
    : [["python3", []], ["python", []]];
  if (windows && !configured) {
    env.PYTHON_MANAGER_AUTOMATIC_INSTALL = "false";
    delete env.PYLAUNCHER_ALLOW_INSTALL;
    delete env.PYLAUNCHER_ALWAYS_INSTALL;
  }
  for (const [command, prefix] of candidates) {
    // The Windows launcher and Store aliases can return the same exit codes as a user program.
    // Check the candidate before handing it the CLI arguments so the command runs at most once.
    if (windows && !configured) {
      const probe = spawnSync(command, [...prefix, "-I", "-S", "-c",
        "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"],
      { env, stdio: "ignore", windowsHide: true, timeout: 5000 });
      if (probe.signal === "SIGINT") return 130;
      if (probe.signal === "SIGTERM") return 143;
      if (probe.error || probe.status !== 0) continue;
    }
    const result = spawnSync(command, [...prefix, "-I", "-X", "utf8", "-c", launcher, packageDir, ...args],
      { env, stdio: "inherit", windowsHide: true });
    if ((!windows || configured) && (result.error?.code === "ENOENT" || result.status === runtimeMissing)) continue;
    if (result.signal === "SIGINT") return 130;
    if (result.signal === "SIGTERM") return 143;
    if (!result.error && result.status !== null) return result.status;
    break;
  }
  const error = { code: "PYTHON_UNAVAILABLE", message: "ADP CLI requires Python 3.10 or newer.", retryable: false,
    fix: "Install Python and make it available on PATH, or set ADP_PYTHON to its executable." };
  if (args.includes("--json")) process.stdout.write(`${JSON.stringify({ status: "failed", error })}\n`);
  else process.stderr.write(`${error.message} ${error.fix}\n`);
  return 1;
}

const args = process.argv.slice(2);
if (args.length === 1 && ["--profile-write", "--profile-clear"].includes(args[0])) {
  try {
    if (args[0] === "--profile-write") writeProfile();
    else clearProfile();
  } catch {
    process.exitCode = 1;
  }
} else {
  process.exitCode = launch(args);
}
