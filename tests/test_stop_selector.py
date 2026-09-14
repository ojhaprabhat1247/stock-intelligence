import pytest

from app.analysis.stop_selector import (
    select_long_stop_anchor,
)


def test_latest_swing_low_is_selected():

    technical = {
        "latest_low": {
            "price": 1200.0,
            "index": 100,
        },
        "previous_low": {
            "price": 1150.0,
            "index": 80,
        },
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "VALID"
    assert result["anchor_price"] == 1200.0
    assert result["source"] == "LATEST_SWING_LOW"


def test_previous_swing_low_is_used_if_latest_is_above_entry():

    technical = {
        "latest_low": {
            "price": 1300.0,
            "index": 100,
        },
        "previous_low": {
            "price": 1215.0,
            "index": 80,
        },
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "VALID"
    assert result["anchor_price"] == 1215.0
    assert result["source"] == "PREVIOUS_SWING_LOW"


def test_wait_when_no_valid_swing_low_exists():

    technical = {
        "latest_low": {
            "price": 1300.0,
        },
        "previous_low": {
            "price": 1270.0,
        },
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "WAIT_FOR_STRUCTURE"
    assert result["anchor_price"] is None

    assert (
        result["reason"]
        == "NO_VALID_SWING_LOW_BELOW_ENTRY"
    )


def test_missing_latest_low_can_use_previous_low():

    technical = {
        "latest_low": None,
        "previous_low": {
            "price": 1210.0,
        },
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "VALID"
    assert result["anchor_price"] == 1210.0
    assert result["source"] == "PREVIOUS_SWING_LOW"


def test_missing_all_swings_returns_wait():

    technical = {
        "latest_low": None,
        "previous_low": None,
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "WAIT_FOR_STRUCTURE"


def test_invalid_entry_price_raises():

    with pytest.raises(
        ValueError,
        match="Entry price must be positive",
    ):
        select_long_stop_anchor(
            entry_price=0,
            technical_state={},
        )


def test_invalid_technical_state_raises():

    with pytest.raises(
        ValueError,
        match="Technical state must be a dictionary",
    ):
        select_long_stop_anchor(
            entry_price=1250.0,
            technical_state=None,
        )


def test_negative_swing_low_is_not_used():

    technical = {
        "latest_low": {
            "price": -10.0,
        },
        "previous_low": {
            "price": 1200.0,
        },
    }

    result = select_long_stop_anchor(
        entry_price=1250.0,
        technical_state=technical,
    )

    assert result["status"] == "VALID"
    assert result["anchor_price"] == 1200.0
    assert result["source"] == "PREVIOUS_SWING_LOW"