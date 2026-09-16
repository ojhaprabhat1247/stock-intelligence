from __future__ import annotations

import pytest

from app.data.providers.angel_one import AngelOneProvider


class SearchMustNotRunClient:
    def searchScrip(self, *args, **kwargs):
        raise AssertionError(
            "searchScrip must not be called for canonical index aliases."
        )


@pytest.mark.parametrize(
    ("ticker", "expected"),
    [
        ("^NSEI", ("NSE", "Nifty 50", "99926000")),
        ("^NSEBANK", ("NSE", "Nifty Bank", "99926009")),
        ("^CNXIT", ("NSE", "Nifty IT", "99926008")),
        ("^CNXENERGY", ("NSE", "Nifty Energy", "99926020")),
        ("^CNXFMCG", ("NSE", "Nifty FMCG", "99926021")),
        ("^CNXPHARMA", ("NSE", "Nifty Pharma", "99926023")),
        ("^CNXAUTO", ("NSE", "Nifty Auto", "99926029")),
        ("^CNXMETAL", ("NSE", "Nifty Metal", "99926030")),
    ],
)
def test_resolves_supported_index_alias_without_search(
    ticker: str,
    expected: tuple[str, str, str],
) -> None:
    provider = AngelOneProvider(
        client=SearchMustNotRunClient(),
        retry_backoff_seconds=0,
        chunk_pause_seconds=0,
    )

    assert provider._resolve_symbol(ticker) == expected


def test_index_alias_resolution_is_case_and_space_tolerant() -> None:
    provider = AngelOneProvider(
        client=SearchMustNotRunClient(),
        retry_backoff_seconds=0,
        chunk_pause_seconds=0,
    )

    assert provider._resolve_symbol("  ^cnxit  ") == (
        "NSE",
        "Nifty IT",
        "99926008",
    )


def test_empty_ticker_still_fails_closed() -> None:
    provider = AngelOneProvider(
        client=SearchMustNotRunClient(),
        retry_backoff_seconds=0,
        chunk_pause_seconds=0,
    )

    with pytest.raises(ValueError, match="Ticker cannot be empty"):
        provider._resolve_symbol("   ")
