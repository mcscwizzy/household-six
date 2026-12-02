# Synology deployment guide

Household Six currently uses FastAPI/Uvicorn, SQLAlchemy, SQLite/WAL, additive Alembic migrations and a modular JavaScript client. Docker Compose runs the same web runtime. This guide describes a deployment procedure; the current branch has not been installed or accepted on a physical Synology NAS.

## Before installing

1. Confirm the NAS CPU architecture is supported by the pinned `python:3.12.8-slim-bookworm` image and that the model (if enabled) fits available memory. The app container is limited to one CPU and 512 MB; optional Ollama uses two CPUs and 4 GB, one loaded model and one concurrent inference.
2. Create protected local NAS folders for application data, document/photo files and backups. Document and photo directories default under `/app/data` in the persistent `DATA_PATH` volume. Keep SQLite and uploaded files on the NAS's local filesystem, not an SMB/NFS mount. Restrict access to the data and backup folders.
3. Clone the reviewed commit or pin the image you intend to run. Create a private `.env` based on `.env.example` and set `DATA_PATH`, `BACKUP_PATH`, `HOST_PORT`, `BIND_ADDRESS`, `APP_URL` and `HOUSEHOLD_TIMEZONE`. Keep `APP_URL` consistent with the HTTPS origin used by family devices.
4. Keep AI and MCP disabled unless deliberately configured. Ollama is on the private Compose network and does not publish a host port. Do not expose database or model services.

## Trusted LAN access

The app binds to loopback by default. For Synology Reverse Proxy, configure DSM to terminate HTTPS with a trusted certificate, set `BIND_ADDRESS=0.0.0.0`, and proxy to the chosen `HOST_PORT`. Preserve the original Host and forwarded HTTPS scheme, and configure the app's `APP_URL` to the HTTPS origin. Do not publish the app's HTTP port on the router. Verify the browser address is HTTPS and the session cookie is Secure before creating household data.

The optional Caddy profile can serve trusted local HTTPS after household devices trust its local certificate. It is optional and can use a configurable HTTPS port. Follow [LOCAL_HTTPS.md](LOCAL_HTTPS.md). Do not forward public router ports or automatically change router/firewall configuration.

## Start and check

On a system with the Compose v2 plugin:

```sh
docker compose config
docker compose up -d --build household-six
docker compose ps
docker compose logs --tail=100 household-six
```

Migration 030 was built with Docker Compose v1.29.2 through `docker-compose` on a local x86_64 Docker Engine. The app reached healthy status, preserved an authenticated session and synthetic household records, retained the inventory expiry job, delivered a low-stock notice, and retained adult-only maintenance and vehicle reminders after container restart. The synthetic child received a generic announcement notification, and the owner received an alert for the child's pending chore review. The schema-30 restart check confirmed the habit interval columns exist; unit tests cover anchor-date calculations and reminder reconciliation. Migration 029 also provides durable authentication throttling. A previous separate named-volume restore passed `PRAGMA integrity_check` at schema 28 and retained seven source-linked reminders, an uploaded file and the configuration snapshot. One post-restart sample read 0.24% CPU and 73.7 MiB / 512 MiB; this is not a sustained capacity test. Compose v2 and a physical NAS are not established by these local runs.

The service uses a non-root user, read-only container filesystem, dropped capabilities, `no-new-privileges`, health check, restart policy, bounded CPU/memory, and rotated JSON logs. Persistent data and backups use separate named volumes by default. Review port and volume names before deploying alongside existing NAS applications.

## Backups, migrations and rollback

Schedule the instructions in [BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md) with DSM Task Scheduler, then copy protected backups to an independent location. Before an upgrade, stop writes, capture a backup, note the current image/commit and test restoration into a new disposable volume. Migrations are additive; retain the old image and a verified backup until the upgraded app is accepted. Never point a rollback at a database already modified by a newer schema without first restoring a compatible snapshot.

Migrations 018 and 035 store uploaded documents and photos inside the persistent data volume; migration 036 adds household chore reminder times, migration 037 adds durable household revision tracking for SSE reconnects; migration 038 adds recurring calendar occurrence overrides; migration 039 adds event categories; migration 040 assigns existing events to each household Family calendar; migration 041 preserves photo rows and their revision triggers while allowing MP4/WebM files up to 25 MB; migration 042 adds bounded hashed rate counters for the optional Streamable HTTP endpoint. A local Compose v1.29.2 run migrated and health-checked schema 42, preserved synthetic household records and uploaded files across restart, and a separately built optional-MCP image passed real SDK scoped tool calls. A schema-42 archive restored to a separately named empty volume; SQLite integrity and revision 042 passed, document/photo original/thumbnail hashes matched, the allowlisted configuration validated, and authenticated smoke checks loaded restored records through the app. This is local Linux evidence, not Synology acceptance. Repeat upgrade, backup and restore rehearsal on the target NAS before relying on the deployment.

## Production readiness checklist

- Verify CPU architecture, local data/document volume behavior, available memory, restart after DSM reboot and health status on the target NAS.
- Verify trusted HTTPS and Secure cookies through the actual Synology Reverse Proxy on each household device; document trusted LAN hostnames and certificate renewal.
- Configure scheduled backups, an independent encrypted copy, and a restore rehearsal that validates database rows and a downloaded document.
- Review local firewall and proxy access; leave router port forwarding disabled.
- Complete the current security, feature and physical-device acceptance checklists before household production use.

No physical Synology, iPhone or iPad verification is claimed. The current continuation branch is not a final production release; see [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
