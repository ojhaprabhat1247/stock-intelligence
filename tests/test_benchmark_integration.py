from app.data.benchmark_data import (
    get_benchmark_data,
)


def test_live_nifty50_benchmark():

    data = get_benchmark_data(
        ticker="^NSEI",
        period="1y",
        interval="1d",
    )

    assert not data.empty
    assert len(data) >= 200

    assert "Open" in data.columns
    assert "High" in data.columns
    assert "Low" in data.columns
    assert "Close" in data.columns
    assert "Volume" in data.columns

    assert data["Close"].iloc[-1] > 0