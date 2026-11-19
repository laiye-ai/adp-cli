# Connection, upgrades, and troubleshooting

## API Key and connection

Use `adp config get --json` to inspect the effective region, service URL, tenant, and credential source. Run `adp doctor --json` for a connectivity and authentication check when needed. It is available before attempting a business task. Use `adp version --json` when a reported issue depends on the installed CLI version.

Run `adp config set` in a terminal to enter and save an API Key. In automated environments, set `ADP_API_KEY` securely. The environment variable takes precedence over the saved Key. Use the portal for the account's region. [Get a China API Key](https://adp.laiye.com?from=getkey&utm_source=cli_v2) · [Get a Global API Key](https://adp-global.laiye.com?from=getkey&utm_source=cli_v2)

Use the region or service address already configured for the account. The CLI can detect the region of an API Key when the public cloud address is unspecified. For an explicitly selected region, use `--region cn` or `--region global` with the intended command. For a custom deployment, use the service URL and tenant supplied by the user with `--api-base-url` and `--tenant`.

Do not infer account region from the user's language. Connection checks and balance lookups are available when needed; they are not required before every business request. File formats, size limits, and page limits depend on the selected capability and deployment, so do not apply one universal limit to every command.

## CLI upgrades

For a published npm installation, `adp update --check` checks the current release channel. `adp update` installs an available update, and `adp update --version VERSION` installs a specified published version. Stable builds check `latest`; prerelease builds check `beta`.

For a local `.tgz` preview, install the newly supplied archive with `npm install -g "PATH_TO_NEW_PACKAGE.tgz"`. Preview builds can share a version number, so use the path to the new archive.

## Errors and exit codes

With `--json`, read `error.code`, `error.message`, and any `fix` or `action_url`. For batches, inspect `files[].error`. A polling failure may include `query_error` and the original `task_ref`.

- For missing credentials, use the regional link in the CLI error when available and ask the user to configure the Key locally.
- For rejected credentials or a target mismatch, check the Key's account region, service URL, and tenant. Keep credentials out of chat, command examples, and logs.
- For insufficient credits, use the billing message from the business response and send the matching regional portal link if needed. Run `adp credit --json` when the user asks for their balance.
- For `RATE_LIMITED` (HTTP 429), reduce concurrency or request frequency and wait for `retry_after` when present.
- For a failed file in a batch, read that item's `error` and preserve successful results. If `acceptance_unknown` is present, check for an existing task reference or confirm acceptance before retrying a paid submission.

Task polling permits up to three retries for consecutive retryable query errors within the waiting window, honoring `retry_after` when returned. A successful query resets that failure count. A polling error does not trigger another submission. The CLI does not automatically retry a paid submission; neither a network timeout nor an uncertain response proves it was rejected. Do not switch the same work to an asynchronous submission or another extraction method just to recover from an ambiguous response.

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
