# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.0.10] - 2026-11-27

### Changed

- Confirmed on the Unraid deploy: the scheduled price and usage job runs every 3 hours.

## [0.0.9] - 2026-11-27

### Changed

- The scheduled price and usage job runs every 3 hours. Docker Compose sets `JOB_INTERVAL_HOURS=3`, which overrides a longer interval in `.env`.

## [0.0.8] - 2026-11-27

### Changed

- Confirmed on the Unraid deploy: usage is read only from metering point `571313161102921573` (Nordfeldvej 21).

## [0.0.7] - 2026-11-27

### Fixed

- Usage pulls no longer fail when the API key has more than one active address. The web app and client only read metering point `571313161102921573` (Nordfeldvej 21). Set `ELOVERBLIK_METERING_POINT_ID` to override it. Requests for any other id are refused.

## [0.0.6] - 2026-09-21

### Fixed

- The long-running web process refreshes the ElOverblik data-access token after 23 hours and once after HTTP 401, so Get data and the scheduled usage pull no longer fail with `POST /meterdata/gettimeseries/... 401 Unauthorized` once the token expires.

## [0.0.5] - 2026-09-18

### Added

- Background job every 6 hours that stores day-ahead hourly prices for today and tomorrow, and backfills ElOverblik usage for recent days that are still missing (DataHub is typically 2–3 days behind).
- Job log file plus `eloverblick.job_logs` / `job_state` / `hour_prices` tables. The Jobs page can start, stop, and run the job and shows the log.
- `WEB_PORT` from `.env` is used for the published Docker port and the app listen port.

## [0.0.4] - 2026-09-18

### Added

- FastHTML web interface in `web/` that stores usage in PostgreSQL and lists years, months, days, and hours that already have data.
- Separate `eloverblick` tables for hours, days, months, and years, each with `scraped_at`.
- On a day, Get data pulls the day total and that day's hours. If the day is already stored, the UI asks whether to pull again.
- Docker Compose deploy (existing Postgres, Unraid-friendly) documented in `web.md`.

## [0.0.3] - 2026-09-18

### Added

- `usage_for_date`, `usage_for_month`, and `usage_for_year` on `CustomerApi` return a single kWh value.
- `example_highlevel.md` with imports, timezone, address selection, and those three calls.

## [0.0.2] - 2026-09-18

### Added

- `example.md` with the Python commands to run the high-level client:
  1. set `ELOVERBLIK_TOKEN`
  2. initialize `CustomerApi`
  3. list and select the address to use
  4. total usage for a specific date
  5. 24 hours of usage for a specific date (`hours_for_day`)
  6. daily usage for a given month (`days_for_month`)
  7. monthly usage for a whole year (`months_for_year`)

## [0.0.1] - 2026-09-18

### Added

- Initial version of the project.
- OOP Python package in `script/` for the Customer API (token, metering points, yearly/monthly/daily/hourly time series).
- `script.md` documentation for the Python code.
- `addresses()` lists every installation on the API key with consumer name and `active` / `moved_out` status.
- `select_address()` stores the active address (or an explicit alternative) for later usage calls.
