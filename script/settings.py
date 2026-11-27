"""Runtime settings. The refresh token is always read from the environment."""

from __future__ import annotations

import os

from script.exceptions import MissingTokenError

TOKEN_ENV_VAR = "ELOVERBLIK_TOKEN"
METER_ENV_VAR = "ELOVERBLIK_METERING_POINT_ID"
# Nordfeldvej 21, 2700 Brønshøj. The only meter this app is allowed to read.
DEFAULT_METERING_POINT_ID = "571313161102921573"
API_BASE_URL = "https://api.eloverblik.dk/customerapi/api"
API_VERSION = "1.0"


class Settings:
    """Holds the refresh token, pinned meter, and API base URL used by CustomerApi."""

    def __init__(
        self,
        refresh_token: str,
        base_url: str = API_BASE_URL,
        metering_point_id: str = DEFAULT_METERING_POINT_ID,
    ):
        token = (refresh_token or "").strip()
        if not token:
            raise MissingTokenError(
                f"{TOKEN_ENV_VAR} must be set before the Python code will work."
            )
        meter = (metering_point_id or "").strip() or DEFAULT_METERING_POINT_ID
        self.refresh_token = token
        self.metering_point_id = meter
        self.base_url = base_url.rstrip("/")
        self.api_version = API_VERSION

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings from the environment.

        Usage is always read from one metering point. ELOVERBLIK_METERING_POINT_ID
        overrides the built-in Nordfeldvej id when set.
        """
        return cls(
            os.environ.get(TOKEN_ENV_VAR, ""),
            metering_point_id=os.environ.get(METER_ENV_VAR, DEFAULT_METERING_POINT_ID),
        )
