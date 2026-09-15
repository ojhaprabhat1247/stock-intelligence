import pytest

from app.data.providers.factory import (
    get_live_quote_provider,
    get_market_data_provider,
    register_live_quote_provider,
    reset_live_quote_providers,
)
from app.data.providers.yahoo import (
    YahooProvider,
)


def test_get_yahoo_provider():

    provider = get_market_data_provider(
        "YAHOO"
    )

    assert isinstance(
        provider,
        YahooProvider,
    )


def test_provider_name_is_case_insensitive():

    provider = get_market_data_provider(
        "yahoo"
    )

    assert provider.name == "YAHOO"


def test_unknown_provider_raises():

    with pytest.raises(
        ValueError,
        match="Unsupported market data provider",
    ):
        get_market_data_provider(
            "UNKNOWN"
        )


def test_live_provider_is_shared_singleton():

    class FakeLiveProvider:

        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    register_live_quote_provider(
        "TEST_LIVE_SHARED",
        FakeLiveProvider,
    )

    try:

        first = get_live_quote_provider(
            "TEST_LIVE_SHARED"
        )

        second = get_live_quote_provider(
            "test_live_shared"
        )

        assert first is second

    finally:
        reset_live_quote_providers()


def test_live_provider_kwargs_allowed_on_creation():

    class FakeLiveProvider:

        def __init__(self, value):
            self.value = value

        def close(self):
            pass

    register_live_quote_provider(
        "TEST_LIVE_KWARGS",
        FakeLiveProvider,
    )

    try:

        provider = get_live_quote_provider(
            "TEST_LIVE_KWARGS",
            value=123,
        )

        assert provider.value == 123

    finally:
        reset_live_quote_providers()


def test_live_provider_kwargs_rejected_after_creation():

    class FakeLiveProvider:

        def __init__(self, value=1):
            self.value = value

        def close(self):
            pass

    register_live_quote_provider(
        "TEST_LIVE_EXISTING",
        FakeLiveProvider,
    )

    try:

        first = get_live_quote_provider(
            "TEST_LIVE_EXISTING"
        )

        assert first.value == 1

        with pytest.raises(
            ValueError,
            match="already been created",
        ):
            get_live_quote_provider(
                "TEST_LIVE_EXISTING",
                value=2,
            )

    finally:
        reset_live_quote_providers()


def test_unknown_live_provider_raises():

    with pytest.raises(
        ValueError,
        match="Unsupported live quote provider",
    ):
        get_live_quote_provider(
            "UNKNOWN_LIVE_PROVIDER"
        )


def test_reset_closes_shared_provider():

    created = []

    class FakeLiveProvider:

        def __init__(self):
            self.closed = False
            created.append(self)

        def close(self):
            self.closed = True

    register_live_quote_provider(
        "TEST_LIVE_RESET",
        FakeLiveProvider,
    )

    provider = get_live_quote_provider(
        "TEST_LIVE_RESET"
    )

    assert provider.closed is False

    reset_live_quote_providers()

    assert provider.closed is True


def test_reset_creates_new_instance_next_time():

    class FakeLiveProvider:

        def close(self):
            pass

    register_live_quote_provider(
        "TEST_LIVE_NEW_INSTANCE",
        FakeLiveProvider,
    )

    first = get_live_quote_provider(
        "TEST_LIVE_NEW_INSTANCE"
    )

    reset_live_quote_providers()

    second = get_live_quote_provider(
        "TEST_LIVE_NEW_INSTANCE"
    )

    try:
        assert first is not second

    finally:
        reset_live_quote_providers()