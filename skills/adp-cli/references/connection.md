# Connection, upgrades, and troubleshooting

## API Key and connection

Use `adp config` to inspect the effective region, service URL, tenant, language, and credential source. It is equivalent to `adp config get`; add `--json` for structured output, where the service URL field is `api_base_url`. Run `adp config check --json` for an online connectivity and authentication check when needed. It is available before attempting a business task. Use `adp version --json` when a reported issue depends on the installed CLI version.

Run `adp config set` in a terminal to enter and save an API Key. In automated environments, set `ADP_API_KEY` securely. The environment variable takes precedence over the saved Key. Use the portal for the account's region. [Get a China API Key](https://adp.laiye.com?from=getkey&utm_source=cli_v2) · [Get a Global API Key](https://adp-global.laiye.com?from=getkey&utm_source=cli_v2)

Use the region or service address already configured for the account. The CLI can detect the region of an API Key when the public cloud address is unspecified. Save an explicit region and language with `config set`:

```sh
adp config set --region cn --lang zh
adp config --json
adp parse report.pdf --json
```

Use `adp config set --region global --lang en` for the Global public cloud. For a custom deployment, save the service URL and tenant supplied by the user, together with its region:

```sh
adp config set --api-base-url https://adp.example.com --region cn --tenant laiye --lang zh
```

Changing only these settings preserves the saved Key without asking for it again. `--region`, `--api-base-url`, `--tenant`, and `--lang` are accepted only by `adp config set`. Subsequent business commands, help, command discovery, and guide reading use the saved configuration. For automation, `ADP_REGION`, `ADP_API_BASE_URL`, `ADP_TENANT_NAME`, and `ADP_LANG` can override the corresponding saved settings; `ADP_ACCEPT_LANGUAGE` is also supported for the response language. Environment overrides apply to that process and do not rewrite the saved configuration.

Run `adp config set --help` for configuration options. Each command's help groups options by purpose. `--json` remains an output option for the current invocation and is not a saved connection setting.

Do not infer account region from the user's language. Connection checks and balance lookups are available when needed; they are not required before every business request. File formats, size limits, and page limits depend on the selected capability and deployment, so do not apply one universal limit to every command.

## CLI upgrades

Use `adp update --check` to inspect available updates without installing them. Run `adp update` to install a newer published version, then `adp version` to confirm the result. No newer version means the current installation is retained; an older registry version never causes a downgrade.

Stable builds check `latest`. Prerelease builds compare `beta` and `latest` and select an update by version order. A release such as `2.0.0` can replace `2.0.0-beta.1`, while `1.11.0` cannot. After moving to a stable build, future checks use the stable channel.

Updates support both global npm packages and source links registered as the current npm global CLI. Updating a source link switches the global command to the published npm package and preserves the original source directory and saved account configuration. A source checkout run directly without that global registration does not update another installed copy; follow the CLI's installation guidance instead.

For an exact published target, use `adp update --version VERSION`. A target below the current version is rejected. Update checks and installation do not require an API Key or reset the saved account connection.

## Errors and exit codes

With `--json`, read `error.code`, `error.message`, and any `fix` or `action_url`. For batches, inspect `files[].error`. A polling failure may include `query_error` and the original `task_ref`.

- For missing credentials, use the regional link in the CLI error when available and ask the user to configure the Key locally.
- For rejected credentials or a target mismatch, check the Key's account region, service URL, and tenant. Keep credentials out of chat, command examples, and logs.
- For insufficient credits, use the billing message from the business response and send the matching regional portal link if needed. Run `adp credit --json` when the user asks for their balance.
- For `RATE_LIMITED` (HTTP 429), reduce concurrency or request frequency and wait for `retry_after` when present.
- For a failed file in a batch, read that item's `error` and preserve successful results. If `acceptance_unknown` is present, check for an existing task reference or confirm acceptance before retrying a paid submission.

Task polling permits up to three retries for consecutive retryable query errors within the waiting window, honoring `retry_after` when returned. A successful query resets that failure count. A polling error does not trigger another submission. The CLI does not automatically retry a paid submission; neither a network timeout nor an uncertain response proves it was rejected. Do not switch the same work to an asynchronous submission or another extraction method just to recover from an ambiguous response.

Use `--timeout` in new commands. The older `--wait-timeout` spelling remains accepted as a hidden compatibility option for polling.

| Exit code | Meaning |
| --- | --- |
| `0` | Command completed. Check `status` for task completion, since an accepted asynchronous task can still be `pending`. Successful queries of cancelled tasks also return `0`, including batches mixed with succeeded items when no item has an `error` or `query_error`; inspect `files[]` for each actual state. |
| `1` | Other failures, such as a network or service error. |
| `2` | Invalid arguments, configuration, or input. |
| `3` | File, task, or other resource unavailable. |
| `4` | Credential, permission, or credit issue. |
| `5` | Conflict. |
| `6` | Partial batch success. |

## User feedback

When the user authorizes feedback, use `issue` for incorrect results, failures, or other usage problems, and `suggestion` for a requested capability or improvement. Summarize the business scenario, desired result, actual behavior, relevant task references, and steps already tried. Distinguish the user's report from facts verified in responses. The UTF-8 content file must contain 1–1000 characters.

```sh
adp feedback --type issue --content-file ./feedback.txt --json
adp feedback --type suggestion --content-file ./suggestion.txt --no-follow-up --json
```

Ask which specific materials the user agrees to share before adding `--attachment FILE`; repeat the flag for multiple approved local files. Permission to process a document does not by itself authorize sharing it with feedback. Remove API Keys, credentials, and unrelated personal or financial information from the summary and attachments. Use existing local files when available; do not claim that the CLI can retrieve execution logs or extraction configuration for an attachment automatically.

Follow-up is allowed by default; pass `--no-follow-up` when the user declines. After success, keep the returned `data.id` as the feedback reference. If submission fails or acceptance is uncertain, retain the summary and describe that result without claiming the feedback was recorded. Feedback does not promise a release date or service response time.

## Inspect commands and subscriptions

Use `adp schema` for available commands, flags and argument constraints in the configured region. Save a different region with `adp config set --region cn` or `adp config set --region global` before inspecting its commands; no API Key is needed for offline discovery. Use a command path such as `adp schema extract query` for the options of that operation. The full document indexes `commands` and `subcommands` by name. Its `version` identifies the schema format; `cli_version` identifies the installed package. `adp skills show` prints the bundled guide; `adp skills show tasks` opens the task reference.

Use `adp webhook events --json` to discover the supported event names. Use `adp webhook list --json` to read subscriptions and `adp webhook log --webhook-id ID --page 1 --page-size 20` to read delivery history. `adp webhook get-config` remains supported. Use `adp webhook create --help` or `adp webhook update --help` for event and application scope.
