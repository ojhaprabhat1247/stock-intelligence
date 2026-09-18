from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any

import requests


NSE_BASE_URL = "https://www.nseindia.com"

NSE_ANNOUNCEMENTS_PAGE = (
    NSE_BASE_URL
    + "/companies-listing/"
    + "corporate-filings-announcements"
)

NSE_ANNOUNCEMENTS_API = (
    NSE_BASE_URL
    + "/api/corporate-announcements"
)


class NSEAnnouncementTransportError(
    RuntimeError
):
    pass


class NSEAnnouncementTransport:

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        retries: int = 2,
        lookback_days: int = 90,
        session: requests.Session | None = None,
    ) -> None:

        if timeout <= 0:
            raise ValueError(
                "Timeout must be greater than zero."
            )

        if retries < 0:
            raise ValueError(
                "Retries cannot be negative."
            )

        if lookback_days <= 0:
            raise ValueError(
                "Lookback days must be greater than zero."
            )

        self.timeout = float(timeout)
        self.retries = int(retries)
        self.lookback_days = int(
            lookback_days
        )

        self.session = (
            session
            if session is not None
            else requests.Session()
        )

        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 "
                    "(Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 "
                    "(KHTML, like Gecko) "
                    "Chrome/153.0.0.0 "
                    "Safari/537.36"
                ),
                "Accept": (
                    "application/json,"
                    "text/plain,*/*"
                ),
                "Accept-Language": (
                    "en-US,en;q=0.9"
                ),
                "Referer": (
                    NSE_ANNOUNCEMENTS_PAGE
                ),
                "Connection": "keep-alive",
            }
        )

        self._bootstrapped = False

    def _bootstrap(
        self,
        *,
        force: bool = False,
    ) -> None:

        if (
            self._bootstrapped
            and not force
        ):
            return

        try:
            response = self.session.get(
                NSE_ANNOUNCEMENTS_PAGE,
                timeout=self.timeout,
            )

            response.raise_for_status()

        except requests.RequestException as error:

            self._bootstrapped = False

            raise NSEAnnouncementTransportError(
                "Unable to initialize NSE "
                "announcement session."
            ) from error

        self._bootstrapped = True

    @staticmethod
    def _date_text(
        value: date | datetime,
    ) -> str:

        if isinstance(
            value,
            datetime,
        ):
            value = value.date()

        return value.strftime(
            "%d-%m-%Y"
        )

    def _params(
        self,
        symbol: str,
        *,
        from_date: date | datetime | None,
        to_date: date | datetime | None,
    ) -> dict[str, str]:

        normalized_symbol = (
            str(symbol)
            .strip()
            .upper()
        )

        if not normalized_symbol:
            raise ValueError(
                "Symbol is required."
            )

        if to_date is None:
            end_date = date.today()

        elif isinstance(
            to_date,
            datetime,
        ):
            end_date = to_date.date()

        else:
            end_date = to_date

        if from_date is None:
            start_date = (
                end_date
                - timedelta(
                    days=self.lookback_days
                )
            )

        elif isinstance(
            from_date,
            datetime,
        ):
            start_date = from_date.date()

        else:
            start_date = from_date

        if start_date > end_date:
            raise ValueError(
                "from_date cannot be after to_date."
            )

        return {
            "index": "equities",
            "symbol": normalized_symbol,
            "from_date": (
                self._date_text(
                    start_date
                )
            ),
            "to_date": (
                self._date_text(
                    end_date
                )
            ),
        }

    def fetch(
        self,
        symbol: str,
        *,
        from_date: date | datetime | None = None,
        to_date: date | datetime | None = None,
    ) -> list[dict[str, Any]]:

        params = self._params(
            symbol,
            from_date=from_date,
            to_date=to_date,
        )

        last_error: Exception | None = None

        for attempt in range(
            self.retries + 1
        ):

            try:
                self._bootstrap(
                    force=attempt > 0
                )

                response = self.session.get(
                    NSE_ANNOUNCEMENTS_API,
                    params=params,
                    timeout=self.timeout,
                )

                if response.status_code in {
                    401,
                    403,
                }:
                    self._bootstrapped = False

                    raise (
                        NSEAnnouncementTransportError(
                            "NSE rejected announcement "
                            "session."
                        )
                    )

                response.raise_for_status()

                content_type = (
                    response.headers.get(
                        "Content-Type",
                        "",
                    )
                    .lower()
                )

                if (
                    "json"
                    not in content_type
                ):
                    raise (
                        NSEAnnouncementTransportError(
                            "NSE announcement endpoint "
                            "returned non-JSON data."
                        )
                    )

                payload = response.json()

                if isinstance(
                    payload,
                    list,
                ):
                    return [
                        item
                        for item in payload
                        if isinstance(
                            item,
                            dict,
                        )
                    ]

                if isinstance(
                    payload,
                    dict,
                ):
                    for key in (
                        "data",
                        "records",
                        "announcements",
                    ):
                        records = (
                            payload.get(
                                key
                            )
                        )

                        if isinstance(
                            records,
                            list,
                        ):
                            return [
                                item
                                for item
                                in records
                                if isinstance(
                                    item,
                                    dict,
                                )
                            ]

                raise (
                    NSEAnnouncementTransportError(
                        "Unexpected NSE announcement "
                        "response structure."
                    )
                )

            except (
                requests.RequestException,
                ValueError,
                NSEAnnouncementTransportError,
            ) as error:

                last_error = error

                self._bootstrapped = False

                if attempt >= self.retries:
                    break

                time.sleep(
                    0.75
                    * (
                        attempt + 1
                    )
                )

        raise NSEAnnouncementTransportError(
            "NSE corporate announcement "
            "fetch failed after retries."
        ) from last_error

    def __call__(
        self,
        symbol: str,
    ) -> list[dict[str, Any]]:

        return self.fetch(
            symbol
        )