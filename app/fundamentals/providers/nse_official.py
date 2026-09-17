from __future__ import annotations

from datetime import datetime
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
            company_type=CompanyFinancialType.GENERAL,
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