import pandas as pd

from app.data.providers.yahoo import YahooProvider


def test_yahoo_provider_name():

    provider = YahooProvider()

    assert provider.name == "YAHOO"


def test_yahoo_provider_returns_dataframe(
    monkeypatch,
):

    expected = pd.DataFrame({
        "Close": [100.0]
    })

    def fake_download(*args, **kwargs):
        return expected

    monkeypatch.setattr(
        "app.data.providers.yahoo.yf.download",
        fake_download,
    )

    provider = YahooProvider()

    result = provider.get_benchmark_data(
        ticker="^NSEI",
    )

    assert isinstance(
        result,
        pd.DataFrame,
    )

    assert result.equals(expected)