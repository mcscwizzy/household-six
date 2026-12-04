# Synology deployment guide

Household Six uses FastAPI/Uvicorn, SQLAlchemy, SQLite/WAL, additive Alembic migrations and a modular JavaScript client. This is a deployment procedure, not a physical-device acceptance report: the current branch has not been installed on a Synology NAS or accepted on an iPhone/iPad.

Current local candidate evidence (December 4, 2026; schema 48; based on `5fe466324ec9565822c2e1f6d5f911dd99b2ebf9`): Docker Compose v1.29.2 and Docker Engine 29.1.3 built the image, passed the health check, preserved synthetic household state across authenticated restart, and restored the archive into a separate empty named volume. The restored app passed SQLite integrity, reported Alembic revision `048_meal_leftovers`, and served the synthetic meal, document, photo and thumbnail records through authenticated requests. Temporary projects, volumes, archive and image were removed. GitHub Actions push [#342](https://github.com/mcscwizzy/household-six/actions/runs/47308184228) and PR [#343](https://github.com/mcscwizzy/household-six/actions/runs/47308193928) passed all five jobs on candidate head `5429dc32e9cf560f962b2490b36175c03d4eaf46` (code/test commit `5fe466324ec9565822c2e1f6d5f911dd99b2ebf9`), including 450 tests in each unit/static job (446 passed, 4 skipped), Compose restart/persistence, Chromium/WebKit, dependency audits and both CodeQL analyses. See the [README](../README.md) for browser artifacts and details. The audits report known-advisory status only; they do not prove zero vulnerabilities. This local Linux rehearsal does not establish Synology CPU architecture compatibility or physical NAS, iPhone/iPad, reverse-proxy, household-load or recovery acceptance.

Automated readiness check (December 3, 2026, local time; code/test head `c931f8d1cdbcbeb711b2b6d8e0cfcb696698e183`, schema 47): push run [#47259354650](https://github.com/mcscwizzy/household-six/actions/runs/47259354650) and PR run [#47259363170](https://github.com/mcscwizzy/household-six/actions/runs/47259363170) passed all five CI jobs. Each unit/static run completed 444 tests (440 passed, 4 skipped); both Compose restart/persistence jobs and Chromium/WebKit runs passed. Candidate browser artifacts are [push 15805188948](https://github.com/mcscwizzy/household-six/actions/runs/47259354650/artifacts/15805188948) and [PR 15804414546](https://github.com/mcscwizzy/household-six/actions/runs/47259363170/artifacts/15804414546). The full local Python suite completed 444 tests (393 passed, 51 skipped); a focused live HTTP household-insert spoof regression passed. Local schema-47 Compose restart and separate-volume archive restore passed on Linux. These checks do not establish physical Synology, household-load or iPhone/iPad acceptance.

Latest local Compose evidence (December 3, 2026): schema 47 built and served authenticated requests; synthetic household state survived restart. A complete archive restored to a separate disposable volume, reached Alembic revision 047, passed SQLite integrity and authenticated persistence checks, and verified document/photo metadata and file hashes. An encrypted synthetic OAuth token decrypted after restore when the original test key was supplied; the non-secret configuration snapshot omitted that key and the OAuth client secret. Test keys, containers, volumes and the unique image were removed. This is not a physical Synology, household-load, iPhone or iPad acceptance result.

## Before installing

1. Check the NAS CPU architecture against the pinned Python image and confirm that Container Manager can run the Compose file. The app is limited to one CPU and 512 MiB. Optional Ollama uses two CPUs and 4 GiB, one loaded model and one concurrent inference.
2. Keep `DATA_PATH` and `BACKUP_PATH` on protected local NAS storage. SQLite/WAL and uploaded files must not live on SMB/NFS. The defaults are named Docker volumes; a bind mount to a NAS-local folder is also supported. Restrict NAS permissions on these folders.
3. Review a pinned commit, copy `.env.example` to `.env`, and set the household timezone, trusted `APP_URL`, data/backup paths and host port. Protect `.env` with NAS permissions and never commit it. `APP_URL` must exactly match the HTTPS origin families use.
4. Leave AI, MCP and calendar subscriptions disabled unless you deliberately configure them. CalDAV needs a persistent `CALDAV_CREDENTIALS_KEY`; Google/Microsoft additionally need their enable flag, exact registered callback URI, client ID/secret and persistent `CALENDAR_PROVIDER_CREDENTIALS_KEY`. Generate both encryption keys with `openssl rand -hex 32`, store them and OAuth client secrets in a protected secret location outside the app backup, and restore the same values before reusing saved connections. Provider OAuth requires outbound HTTPS and has synthetic test coverage only; enable it only after household provider acceptance. Ollama has no published host port. Do not expose the database or model service.

## Trusted LAN access

In DSM, create a Reverse Proxy rule under **Control Panel → Login Portal → Advanced → Reverse Proxy**. Set the source to the household HTTPS hostname and certificate, then set the destination protocol to HTTP, hostname to `127.0.0.1` and destination port to `HOST_PORT` (8088 by default). The Compose default publishes the app only on host loopback (`BIND_ADDRESS=127.0.0.1`). Keep that setting when the DSM proxy can reach loopback. If the NAS configuration requires a non-loopback bind, set `BIND_ADDRESS=0.0.0.0` only with DSM firewall rules that restrict the port to the NAS reverse proxy and trusted LAN; do not add router port forwarding. Synology documents the source and destination host/port fields and optional access-control profiles in its [DSM Reverse Proxy settings](https://kb.synology.com/en-us/DSM/help/DSM/AdminCenter/system_login_portal_advanced).

Set `APP_URL=https://<trusted-household-hostname>` in `.env`. Uvicorn proxy-header interpretation is disabled, so the app does not rely on `X-Forwarded-Proto`; `APP_URL` controls secure-cookie and trusted-origin behavior. Preserve the original `Host` header. Verify the browser address is HTTPS and the session cookie is Secure before adding household data. Synology’s reverse proxy rules use an explicit source/destination host and port and can be paired with an access-control profile; the exact menu labels vary by DSM version.

The optional Caddy profile can provide local HTTPS on `CADDY_HTTPS_PORT` (8443 by default). It talks to the app over the private Compose network. Its internal certificate authority must be installed and explicitly trusted on each personal device; see [Local HTTPS](LOCAL_HTTPS.md). Do not open router ports or create a public tunnel.

## Start and check

The locally tested command-line workflow used `docker-compose` v1.29.2. A Compose v2 plugin can use the same file with `docker compose`; the installed Synology Compose version still needs target-device verification.

```sh
docker-compose config
docker-compose up -d --build household-six
docker-compose ps
docker-compose logs --tail=100 household-six
curl --fail http://127.0.0.1:8088/api/health
```

Use `docker-compose restart household-six` to restart without changing the container configuration. After changing `.env` or the Compose file, use `docker-compose up -d --build household-six` to apply the new settings. Review `docker-compose config` before starting to confirm the expected loopback bind, host port, data volumes and disabled integrations. Do not use `down -v` for routine upgrades; it removes persistent named volumes. Open the trusted HTTPS URL and create the first owner account during setup. There is no default password.

The app container runs as non-root with a read-only root filesystem, dropped Linux capabilities, `no-new-privileges`, a health check, restart policy, one CPU/512 MiB limits, a 32 MiB temporary filesystem and rotated JSON logs. Data, backups, Caddy state and optional model data use separate named volumes by default. Check port and volume names before installing alongside other NAS applications.

### Locally verified deployment behavior

On December 2, 2026, the base Compose image built with `docker-compose` v1.29.2, migrated and health-checked schema 43, and retained synthetic account/session, planner, reminder, document and photo records across a container restart. A schema-43 archive restored into a separate empty project volume; SQLite integrity and Alembic revision `043_calendar_subscriptions` passed, the subscription table was present, and one document plus two photo files were restored after stored-hash and allowlisted-configuration validation. A single idle container sample reported 77.93 MiB memory and 0.22% CPU under the configured non-root/read-only/1 CPU/512 MiB settings; this is not a workload benchmark. An earlier optional-MCP image passed scoped SDK calls at schema 42. These are local Linux results, not Synology acceptance.

GitHub Actions push run [#67](https://github.com/mcscwizzy/household-six/actions/runs/46993155461) and PR run [#68](https://github.com/mcscwizzy/household-six/actions/runs/46993165965) passed the current schema-44 Compose restart/persistence job. That CI job verifies a disposable container and synthetic records; it does not perform the archive restore or physical NAS checks described above.

The local continuation includes schema 45 for budget-entry edits and soft archives. Its migration preservation test, Docker Compose v1.29.2 restart smoke and separate-volume archive restore passed. The restored database passed integrity and schema 45 checks; edited income, soft-archived expense, allowlisted configuration, one document and two photo files were present. This remains local Linux evidence; physical NAS acceptance is outstanding.

On December 3, 2026, a separate disposable Compose v1.29.2 project reached healthy schema 45 with OCR enabled and AI, MCP and calendar integrations disabled. SQLite integrity and the health endpoint passed. Two idle Docker samples 30 seconds apart reported 0.24–0.26% CPU and 64.89–65.04 MiB of the app's 512 MiB limit. The project, named volumes and unique image were removed. This is a local idle sample only; it does not measure household load, AI inference or Synology hardware.

An earlier local continuation built and health-checked schema 46 with default integrations disabled, preserved authenticated synthetic records across a container restart, and passed SQLite integrity. A complete archive restored into a separate empty named volume; the restored app reached Alembic revision 046, authenticated persistence passed, and a document, photo original and thumbnail passed SHA-256 checks. All disposable test volumes were removed. Backup tests also preserve an encrypted CalDAV credential row while excluding its encryption key. This local Linux rehearsal is not physical Synology/iPhone/iPad acceptance.

Application commit `2023aea` passed all five GitHub Actions jobs in [push run #209](https://github.com/mcscwizzy/household-six/actions/runs/47159213569) and PR run [#210](https://github.com/mcscwizzy/household-six/actions/runs/47159227914). Push run #209 contains 64 browser screenshots. These CI jobs do not substitute for target NAS or iPhone/iPad acceptance. One photo-rendering CodeQL review thread remains unresolved; passing CI does not prove zero vulnerabilities.

Compose v1.29.2 with Docker Engine 29.1.3 returned `KeyError: ContainerConfig` while recreating an existing stopped container: this Engine's image-inspect response omits the `ContainerConfig` field that Compose v1 reads. In the disposable project, removing only the exited app container (without deleting volumes) and creating a fresh app container against the same restored volume worked. This behavior is specific to that local Compose/Engine combination; validate upgrades and recovery on the target NAS before relying on them.

## OAuth callback logging

Google and Microsoft return a short-lived authorization code and state in the callback query string. Keep provider OAuth disabled unless DSM/reverse-proxy access logs omit or redact query strings for `/api/calendar/providers/*/callback`. The application redirects away after consuming the one-use session-bound state, but it cannot control NAS proxy logs.

## Backups, migrations and rollback

Schedule [Backup and restore](BACKUP_AND_RESTORE.md) with DSM Task Scheduler. Copy archives to a second protected location independent of the app’s data volume. Before upgrading, stop writes, create a backup, record the commit/image and test the archive in a new empty volume. The archive includes the SQLite snapshot, documents, photo/video originals and thumbnails, and allowlisted non-secret configuration. It excludes credentials. Manually review and apply configuration after restore.

Migrations are additive. Retain the old image and a verified backup until the upgrade is accepted. Never point an older image at a database already migrated to a newer schema. Restore to a separate empty path; do not overwrite live data. Before switching over, check owner login, a downloaded document, an approved display photo and `PRAGMA integrity_check`.

## Production readiness checklist

- Complete the device-by-device [physical household acceptance checklist](TESTING.md#physical-household-acceptance-checklist) and record each result before calling the system accepted.
- Confirm architecture, Container Manager/Compose version, local volume behavior, health status and automatic restart after a DSM reboot.
- Verify trusted HTTPS, Secure cookies, correct reverse-proxy `Host`, certificate renewal and firewall rules on the actual NAS and household devices.
- Keep router port forwarding disabled. Confirm the app port is loopback-only unless the NAS firewall restricts it to the reverse proxy and trusted LAN.
- Complete first-run owner setup, then check owner, adult, child and read-only display access from separate household sessions.
- Schedule backups, copy one archive to independent storage and restore it into a new volume. Verify the database, documents, photos, thumbnails, configuration and login before switching over.
- Exercise ordinary app restart and NAS reboot; record memory/CPU during household use and optional local AI inference.
- Test Safari installation, portrait/landscape layouts, camera access, screen wake/fullscreen behavior and session revocation on the actual iPhone/iPad. iOS can limit screen wake and browser fullscreen; see [Known limitations](KNOWN_LIMITATIONS.md).
- Keep optional provider integrations, MCP, Ollama and network access disabled unless deliberately configured and separately tested.

Physical Synology, iPhone and iPad checks remain outstanding. This branch is not a final production release; see [Feature parity](FEATURE_PARITY.md) and [Known limitations](KNOWN_LIMITATIONS.md).
