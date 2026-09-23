from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any

from app.fundamentals.providers.base import (
    FundamentalDataUnavailableError,
)
from app.fundamentals.providers.nse import (
    NSEFundamentalProvider,
)
from app.fundamentals.providers.nse_ixbrl import (
    ParsedNSEFiling,
    parse_nse_ixbrl,
)
from app.fundamentals.providers.nse_transport import (
    NSEIntegratedFilingTransport,
)
from app.fundamentals.providers.schemas import (
    CompanyFinancialType,
    RawFinancialPeriod,
    RawFundamentalPayload,
)


class NSEOfficialPayloadFetcher:
    @staticmethod
    def _publication_time(raw):
        """Exchange disclosure clock, never period end or board approval time.

        Observed NSE fields use exchange-local timestamps. Include creation and
        revision clocks conservatively so revised values are not backdated.
        """
        if not raw.get("broadcast_Date"):
            return None
        values = []
        for key in ("broadcast_Date", "creation_Date", "revised_Date"):
            value = raw.get(key)
            if value in (None, "", "-"):
                continue
            try:
                parsed = datetime.strptime(value, "%d-%b-%Y %H:%M:%S")
            except (TypeError, ValueError):
                return None
            values.append(parsed.replace(tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(timezone.utc))
        return max(values) if values else None

    def __init__(
        self,
        transport: NSEIntegratedFilingTransport | None = None,
        max_filings: int = 16,
    ) -> None:
        self.transport = (
            transport
            or NSEIntegratedFilingTransport()
        )
        self.max_filings = max_filings

    @staticmethod
    def _latest_timestamp(
        filings: list[ParsedNSEFiling],
    ) -> datetime | None:
        values = [
            filing.source_timestamp
            for filing in filings
            if filing.source_timestamp is not None
        ]

        if not values:
            return None

        return max(values)

    @staticmethod
    def _dedupe_periods(
        filings: list[ParsedNSEFiling],
        *,
        annual: bool,
    ) -> tuple[RawFinancialPeriod, ...]:
        selected: dict[
            str,
            tuple[
                datetime | None,
                RawFinancialPeriod,
                object,
            ],
        ] = {}

        for filing in filings:
            period = (
                filing.annual
                if annual
                else filing.quarterly
            )

            if period is None:
                continue

            existing = selected.get(period.period)

            if existing is None:
                selected[period.period] = (
                    filing.source_timestamp,
                    period,
                    filing.end_date,
                )
                continue

            old_timestamp = existing[0]
            new_timestamp = filing.source_timestamp

            if (
                old_timestamp is None
                or (
                    new_timestamp is not None
                    and new_timestamp >= old_timestamp
                )
            ):
                selected[period.period] = (
                    new_timestamp,
                    period,
                    filing.end_date,
                )

        ordered = sorted(
            selected.values(),
            key=lambda item: item[2],
        )

        return tuple(
            item[1]
            for item in ordered
        )

    def __call__(
        self,
        symbol: str,
    ) -> RawFundamentalPayload:
        symbol = symbol.strip().upper()

        records = self.transport.list_financial_filings(
            symbol,
            size=max(20, self.max_filings),
        )

        parsed: list[ParsedNSEFiling] = []
        errors: list[str] = []

        for record in records[: self.max_filings]:
            try:
                html = self.transport.fetch_xbrl_html(
                    record.xbrl_url
                )

                filing = parse_nse_ixbrl(
                    html,
                    record.xbrl_url,
                )

                available_at = self._publication_time(record.raw)
                def with_availability(period):
                    if period is None:
                        return None
                    return replace(period, metadata={**period.metadata,
                        "available_at": available_at,
                        "availability_basis": "NSE_EXCHANGE_DISCLOSURE" if available_at else "UNVERIFIED",
                        "historical_snapshot_verified": False})
                filing = replace(filing, quarterly=with_availability(filing.quarterly),
                                 annual=with_availability(filing.annual))

                if filing.symbol != symbol:
                    errors.append(
                        f"symbol mismatch: "
                        f"{filing.symbol} "
                        f"from {record.xbrl_url}"
                    )
                    continue

                parsed.append(filing)

            except Exception as exc:
                errors.append(
                    f"{record.xbrl_url}: "
                    f"{type(exc).__name__}: {exc}"
                )

        if not parsed:
            detail = (
                errors[0]
                if errors
                else "no usable filings"
            )

            raise FundamentalDataUnavailableError(
                f"No usable NSE financial filings for "
                f"{symbol}: {detail}"
            )

        consolidated = [
            filing
            for filing in parsed
            if "CONSOLIDATED" in filing.nature
        ]

        standalone = [
            filing
            for filing in parsed
            if "STANDALONE" in filing.nature
        ]

        if consolidated:
            selected = consolidated
            reporting_basis = "CONSOLIDATED"

        elif standalone:
            selected = standalone
            reporting_basis = "STANDALONE"

        else:
            raise FundamentalDataUnavailableError(
                f"NSE filings for {symbol} have unknown "
                f"reporting basis"
            )

        annual_periods = self._dedupe_periods(
            selected,
            annual=True,
        )

        quarterly_periods = self._dedupe_periods(
            selected,
            annual=False,
        )

        if (
            not annual_periods
            and not quarterly_periods
        ):
            raise FundamentalDataUnavailableError(
                f"No normalized financial periods for "
                f"{symbol}"
            )

        latest_timestamp = self._latest_timestamp(
            selected
        )

        source_urls = [
            filing.source_url
            for filing in selected
        ]

        raw_data: dict[str, Any] = {
            "provider": "NSE",
            "reporting_basis": reporting_basis,
            "unit": "INR_CRORE",
            "filings_used": source_urls,
            "parse_errors": errors,
        }

        return RawFundamentalPayload(
            symbol=symbol,
            annual=annual_periods,
            quarterly=quarterly_periods,
            source="NSE_OFFICIAL_FILINGS",
            source_timestamp=latest_timestamp,
            # Filing format and consolidated/standalone nature do not verify
            # business type. This adapter has no authoritative classification.
            company_type=CompanyFinancialType.UNKNOWN,
            raw_data=raw_data,
        )


def build_official_nse_provider(
    *,
    transport: NSEIntegratedFilingTransport | None = None,
    max_filings: int = 16,
) -> NSEFundamentalProvider:
    fetcher = NSEOfficialPayloadFetcher(
        transport=transport,
        max_filings=max_filings,
    )

    return NSEFundamentalProvider(
        payload_fetcher=fetcher
    )
