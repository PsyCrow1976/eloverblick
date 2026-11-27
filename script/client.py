"""OOP client for the ElOverblik Customer API."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from script.exceptions import AddressSelectionError, ApiError
from script.models import (
    Aggregation,
    MeteringPoint,
    TimeSeries,
    as_date_str,
    day_bounds,
    month_bounds,
    year_bounds,
)
from script.settings import Settings

MAX_METERING_POINTS_PER_REQUEST = 10
DEFAULT_TIMEZONE = ZoneInfo("Europe/Copenhagen")
# Data-access tokens last about 24 hours. Refresh before that, and again on 401.
ACCESS_TOKEN_TTL = timedelta(hours=23)


class CustomerApi:
    """Talks to the Customer API as one private Danish electricity customer.

    Create with CustomerApi.from_env() so the refresh token is taken from
    ELOVERBLIK_TOKEN. The short-lived data-access token is cached on this
    instance and replaced when it is older than 23 hours or a call returns 401.
    """

    def __init__(self, settings: Settings, timezone: ZoneInfo | None = None):
        self.settings = settings
        self.timezone = timezone or DEFAULT_TIMEZONE
        self._access_token: str | None = None
        self._access_token_fetched_at: datetime | None = None
        self._token_lock = threading.Lock()
        self._selected_address: MeteringPoint | None = None

    @classmethod
    def from_env(cls, timezone: ZoneInfo | None = None) -> CustomerApi:
        """Build a client from ELOVERBLIK_TOKEN."""
        return cls(Settings.from_env(), timezone=timezone)

    def is_alive(self) -> bool:
        """Return True when the API reports that it is operating normally."""
        payload = self._request("GET", "/isalive", authorized=False)
        if isinstance(payload, bool):
            return payload
        if isinstance(payload, dict) and "result" in payload:
            return bool(payload["result"])
        return bool(payload)

    def access_token(self) -> str:
        """Return a data-access token, refreshing it after 23 hours."""
        with self._token_lock:
            if self._access_token_is_fresh():
                return self._access_token or ""
            self._access_token = self._fetch_access_token()
            self._access_token_fetched_at = datetime.now(timezone.utc)
            return self._access_token

    def _access_token_is_fresh(self) -> bool:
        if not self._access_token or self._access_token_fetched_at is None:
            return False
        age = datetime.now(timezone.utc) - self._access_token_fetched_at
        return age < ACCESS_TOKEN_TTL

    def _invalidate_access_token(self, rejected: str) -> None:
        """Drop a token only if it is still the one the API rejected."""
        with self._token_lock:
            if self._access_token == rejected:
                self._access_token = None
                self._access_token_fetched_at = None

    def metering_points(self, include_all: bool = False) -> list[MeteringPoint]:
        """List metering points linked to the customer."""
        query = f"?includeAll={'true' if include_all else 'false'}"
        payload = self._request("GET", f"/meteringpoints/meteringpoints{query}")
        rows = _result_list(payload)
        return [MeteringPoint.from_api(row) for row in rows if isinstance(row, dict)]

    def addresses(self, include_all: bool = False) -> list[MeteringPoint]:
        """Return every address on this API key, with consumer name and status.

        Status is ``active`` or ``moved_out`` (see MeteringPoint.status).
        """
        return self.metering_points(include_all=include_all)

    @property
    def selected_address(self) -> MeteringPoint | None:
        """Address used for usage calls until another one is selected."""
        return self._selected_address

    def select_address(
        self,
        address: str | MeteringPoint | None = None,
        *,
        include_all: bool = False,
    ) -> MeteringPoint:
        """Choose the address used from here on for usage requests.

        With no argument, Settings.metering_point_id is selected. That defaults
        to Nordfeldvej 571313161102921573, so extra active addresses on the
        same API key are ignored. Pass a metering point id, street name,
        consumer name, or MeteringPoint only when it is that same meter.
        """
        points = self.addresses(include_all=include_all)
        if not points:
            raise AddressSelectionError("No addresses are attached to this API key.")

        if address is None:
            pinned = (self.settings.metering_point_id or "").strip()
            if pinned:
                chosen = _match_address(points, pinned)
            else:
                chosen = _unique_active_address(points)
        elif isinstance(address, MeteringPoint):
            chosen = _match_address(points, address.metering_point_id)
        else:
            chosen = _match_address(points, str(address))

        pinned = (self.settings.metering_point_id or "").strip()
        if pinned and chosen.metering_point_id != pinned:
            raise AddressSelectionError(
                "This client only reads metering point "
                f"{pinned}. Refusing {chosen.metering_point_id} "
                f"({chosen.address})."
            )

        self._selected_address = chosen
        return chosen

    def time_series(
        self,
        date_from: date | datetime | str,
        date_to: date | datetime | str,
        aggregation: Aggregation | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> list[TimeSeries]:
        """Fetch time series for the selected address, or explicit meter ids.

        date_from is inclusive and date_to is exclusive (YYYY-MM-DD).
        At most 10 metering point IDs may be requested at once.
        """
        ids = self._allowed_meter_ids(metering_point_ids)
        agg = Aggregation(aggregation)
        path = (
            f"/meterdata/gettimeseries/"
            f"{as_date_str(date_from)}/{as_date_str(date_to)}/{agg.value}"
        )
        payload = self._request(
            "POST",
            path,
            body={"meteringPoints": {"meteringPoint": ids}},
        )
        rows = _result_list(payload)
        series = [TimeSeries.from_api(row, agg) for row in rows if isinstance(row, dict)]
        allowed = set(ids)
        return [
            item
            for item in series
            if not item.metering_point_id or item.metering_point_id in allowed
        ]

    def hourly(
        self,
        date_from: date | datetime | str,
        date_to: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> list[TimeSeries]:
        return self.time_series(date_from, date_to, Aggregation.HOUR, metering_point_ids)

    def hours_for_day(
        self,
        day: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> TimeSeries:
        """Return the 24 hourly readings for one calendar day.

        Uses the selected address unless metering_point_ids is passed.
        """
        date_from, date_to = day_bounds(day)
        return self._one_series(
            self.hourly(date_from, date_to, metering_point_ids),
            as_date_str(day),
        )

    def days_for_month(
        self,
        year: int,
        month: int,
        metering_point_ids: list[str] | str | None = None,
    ) -> TimeSeries:
        """Return daily usage for one calendar month on the selected address."""
        date_from, date_to = _require_range(*month_bounds(year, month), f"{year}-{month:02d}")
        return self._one_series(
            self.daily(date_from, date_to, metering_point_ids),
            f"{year}-{month:02d}",
        )

    def months_for_year(
        self,
        year: int,
        metering_point_ids: list[str] | str | None = None,
    ) -> TimeSeries:
        """Return monthly usage for one calendar year on the selected address."""
        date_from, date_to = _require_range(*year_bounds(year), str(year))
        return self._one_series(
            self.monthly(date_from, date_to, metering_point_ids),
            str(year),
        )

    def usage_for_date(
        self,
        day: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> float:
        """Return total kWh for one calendar day on the selected address."""
        date_from, date_to = day_bounds(day)
        series = self._one_series(
            self.daily(date_from, date_to, metering_point_ids),
            as_date_str(day),
        )
        return series.total()

    def usage_for_month(
        self,
        year: int,
        month: int,
        metering_point_ids: list[str] | str | None = None,
    ) -> float:
        """Return total kWh for one calendar month on the selected address."""
        return self.days_for_month(year, month, metering_point_ids).total()

    def usage_for_year(
        self,
        year: int,
        metering_point_ids: list[str] | str | None = None,
    ) -> float:
        """Return total kWh for one calendar year on the selected address."""
        return self.months_for_year(year, metering_point_ids).total()

    def daily(
        self,
        date_from: date | datetime | str,
        date_to: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> list[TimeSeries]:
        return self.time_series(date_from, date_to, Aggregation.DAY, metering_point_ids)

    def monthly(
        self,
        date_from: date | datetime | str,
        date_to: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> list[TimeSeries]:
        return self.time_series(date_from, date_to, Aggregation.MONTH, metering_point_ids)

    def yearly(
        self,
        date_from: date | datetime | str,
        date_to: date | datetime | str,
        metering_point_ids: list[str] | str | None = None,
    ) -> list[TimeSeries]:
        return self.time_series(date_from, date_to, Aggregation.YEAR, metering_point_ids)

    def _allowed_meter_ids(self, metering_point_ids: list[str] | str | None) -> list[str]:
        """Return meter ids for a request, and reject any id other than the pinned one."""
        pinned = (self.settings.metering_point_id or "").strip()
        if metering_point_ids is None:
            ids = _normalize_ids(pinned or self._selected_meter_id())
        else:
            ids = _normalize_ids(metering_point_ids)
        if pinned:
            foreign = [item for item in ids if item != pinned]
            if foreign:
                raise AddressSelectionError(
                    "This client only reads metering point "
                    f"{pinned}. Refusing {', '.join(foreign)}."
                )
            return [pinned]
        return ids

    def _selected_meter_id(self) -> str:
        pinned = (self.settings.metering_point_id or "").strip()
        if pinned:
            return pinned
        if self._selected_address is None:
            raise AddressSelectionError(
                "No address is selected. Call select_address() first, "
                "or pass metering_point_ids."
            )
        return self._selected_address.metering_point_id

    def _one_series(self, series: list[TimeSeries], label: str) -> TimeSeries:
        if not series:
            raise ApiError(f"No time series returned for {label}.")
        return series[0]

    def _fetch_access_token(self) -> str:
        payload = self._request(
            "GET",
            "/token",
            authorized=False,
            extra_headers={"Authorization": f"Bearer {self.settings.refresh_token}"},
        )
        token = payload.get("result") if isinstance(payload, dict) else payload
        if not token or not isinstance(token, str):
            raise ApiError("Token endpoint did not return an access token.", body=payload)
        return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        authorized: bool = True,
        extra_headers: dict[str, str] | None = None,
        retried: bool = False,
    ) -> Any:
        url = f"{self.settings.base_url}{path}"
        headers = {
            "Accept": "application/json",
            "api-version": self.settings.api_version,
        }
        token_used: str | None = None
        if authorized:
            token_used = self.access_token()
            headers["Authorization"] = f"Bearer {token_used}"
        if extra_headers:
            headers.update(extra_headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read()
                if not raw:
                    return None
                content_type = response.headers.get("Content-Type", "")
                text = raw.decode("utf-8")
                if "json" in content_type or text[:1] in "{[":
                    return json.loads(text)
                if text.lower() in {"true", "false"}:
                    return text.lower() == "true"
                return text
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            parsed: Any = error_body
            try:
                parsed = json.loads(error_body) if error_body else None
            except json.JSONDecodeError:
                parsed = error_body
            if exc.code == 401 and authorized and not retried and token_used:
                self._invalidate_access_token(token_used)
                return self._request(
                    method,
                    path,
                    body=body,
                    authorized=authorized,
                    extra_headers=extra_headers,
                    retried=True,
                )
            raise ApiError(
                f"{method} {path} failed with HTTP {exc.code}: {exc.reason}",
                status_code=exc.code,
                body=parsed,
            ) from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"{method} {path} failed: {exc.reason}") from exc


def _require_range(date_from: date, date_to: date, label: str) -> tuple[date, date]:
    if date_from >= date_to:
        raise ApiError(f"No settled data for {label} yet.")
    return date_from, date_to


def _result_list(payload: Any) -> list[Any]:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        result = payload.get("result")
        if result is None:
            return []
        if isinstance(result, list):
            return result
        return [result]
    return []


def _normalize_ids(metering_point_ids: list[str] | str) -> list[str]:
    if isinstance(metering_point_ids, str):
        ids = [metering_point_ids]
    else:
        ids = list(metering_point_ids)
    ids = [item.strip() for item in ids if item and item.strip()]
    if not ids:
        raise ApiError("At least one metering point ID is required.")
    if len(ids) > MAX_METERING_POINTS_PER_REQUEST:
        raise ApiError(
            f"At most {MAX_METERING_POINTS_PER_REQUEST} metering point IDs "
            "may be requested at once."
        )
    return ids


def _unique_active_address(points: list[MeteringPoint]) -> MeteringPoint:
    active = [point for point in points if point.is_active]
    if len(active) == 1:
        return active[0]
    if not active:
        listing = _format_address_list(points)
        raise AddressSelectionError(
            "No active address is attached to this API key. "
            "Pass an alternative to select_address(). "
            f"Available addresses:\n{listing}"
        )
    listing = _format_address_list(active)
    raise AddressSelectionError(
        "More than one active address is attached to this API key. "
        "Pass the id, street, or name to select_address(). "
        f"Active addresses:\n{listing}"
    )


def _match_address(points: list[MeteringPoint], query: str) -> MeteringPoint:
    matches = [point for point in points if point.matches(query)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        listing = _format_address_list(points)
        raise AddressSelectionError(
            f"No address matched {query!r}. Available addresses:\n{listing}"
        )
    listing = _format_address_list(matches)
    raise AddressSelectionError(
        f"Address query {query!r} matched more than one address:\n{listing}"
    )


def _format_address_list(points: list[MeteringPoint]) -> str:
    lines = []
    for point in points:
        name = point.name or "(no name)"
        lines.append(
            f"  {point.metering_point_id}  {name}  "
            f"{point.address}  [{point.status}]"
        )
    return "\n".join(lines)
