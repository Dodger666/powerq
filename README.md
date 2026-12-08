# powerQuest

Home solar & grid energy monitor: HomeWizard P1 Meter (local API v1) + Huawei FusionSolar kiosk,
stored in SQLite, served by a single FastAPI process with an ECharts web UI
(live power, energy per year → month → day → hour → 5 min, power curves).

Specs: [functional](specs/functional/powerq-functional-spec.md) ·
[technical](specs/technical/powerq-technical-spec.md)

## Development

```sh
uv sync
cp .env.example .env        # then set FUSIONSOLAR_KK (empty = solar disabled)
uv run uvicorn powerq.main:app --reload --port 8000
uv run pytest
uv run ruff check src tests && uv run ruff format src tests
```

Open <http://localhost:8000>.

## Install on the Linux server

Requires `uv` (it downloads Python 3.14 itself) and systemd.

```sh
sudo useradd --system --home /opt/powerq --shell /usr/sbin/nologin powerq
sudo mkdir -p /opt/powerq && sudo chown "$USER" /opt/powerq
# copy or git clone the project into /opt/powerq, then:
cd /opt/powerq
UV_PYTHON_INSTALL_DIR=/opt/powerq/.python uv sync --frozen --no-dev
cp .env.example .env && chmod 600 .env     # edit: FUSIONSOLAR_KK, P1_HOST
mkdir -p data
sudo chown -R powerq:powerq /opt/powerq
sudo cp deploy/powerq.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now powerq
journalctl -u powerq -f
```

`UV_PYTHON_INSTALL_DIR` keeps the uv-managed Python inside `/opt/powerq`, so the
service user can reach it despite `ProtectHome=true`.

The UI has no authentication: keep port 8000 on the LAN only (no router port forwarding).

## Update

```sh
cd /opt/powerq && sudo -u powerq git pull
sudo -u powerq env UV_PYTHON_INSTALL_DIR=/opt/powerq/.python uv sync --frozen --no-dev
sudo systemctl restart powerq
```

Grid data has no loss across restarts (counters are interpolated over the gap). Solar data is
recovered as long as the collector runs again on the same day.

## Backup & restore

A backup is written every night at 03:30 to `data/backup/powerq-YYYY-MM-DD.db` (14 kept).
Copy that folder elsewhere (e.g. a NAS) for off-machine safety.

Restore:

```sh
sudo systemctl stop powerq
sudo -u powerq cp data/backup/powerq-2026-12-01.db data/powerq.db
sudo -u powerq rm -f data/powerq.db-wal data/powerq.db-shm
sudo systemctl start powerq
```

## Recompute

Rebuild the 5-minute energy table from the raw readings (e.g. after a code fix):

```sh
cd /opt/powerq && sudo -u powerq .venv/bin/powerq recompute --from 2026-01-01 --to 2026-12-31
```

## API

| Endpoint | Parameters |
|----------|------------|
| `GET /api/live` | – |
| `GET /api/energy` | `level=all\|year\|month\|day\|hour`, `at=""\|YYYY\|YYYY-MM\|YYYY-MM-DD\|YYYY-MM-DDTHH` |
| `GET /api/power` | `level=day\|hour`, `at=YYYY-MM-DD\|YYYY-MM-DDTHH` |
| `GET /api/health` | – |

## Notes

- The FusionSolar kiosk key (`kk`) is a secret: it lives only in `.env` and is never logged.
- The kiosk is unofficial and may change; the adapter is isolated in `src/powerq/sources/fusionsolar.py`.
- ECharts 6.1.0 is vendored in `src/powerq/static/vendor/` (Apache-2.0, see `ECHARTS-LICENSE`),
  verified against the npm registry sha512 integrity.
