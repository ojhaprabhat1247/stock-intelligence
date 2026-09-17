from datetime import datetime, timezone

from app.analysis.catalyst_adapter import (
    CATALYST_ADAPTER_VERSION,
    financial_payload_to_catalyst_events,
)
from app.fundamentals.providers.schemas import (
    CompanyFinancialType,
    RawFinancialPeriod,
    RawFundamentalPayload,
)


SOURCE_TIME = datetime(
    2026,
    9,
    17,
    12,
    0,
    tzinfo=timezone.utc,
)


def _payload(
    *quarters: RawFinancialPeriod,
    source: str = "NSE_OFFICIAL_FILINGS",
) -> RawFundamentalPayload:
    return RawFundamentalPayload(
        symbol="TEST",
        quarterly=quarters,
        source=source,
        source_timestamp=SOURCE_TIME,
        company_type=CompanyFinancialType.GENERAL,
    )


def test_none_payload_returns_no_events():
    assert (
        financial_payload_to_catalyst_events(
            None
        )
        == ()
    )


def test_non_official_source_is_rejected():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=1,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=12,
            eps=1.2,
        ),
        source="UNVERIFIED_SOURCE",
    )

    assert (
        financial_payload_to_catalyst_events(
            payload
        )
        == ()
    )


def test_less_than_two_quarters_returns_no_event():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=1,
        )
    )

    assert (
        financial_payload_to_catalyst_events(
            payload
        )
        == ()
    )


def test_qoq_fallback_creates_positive_event():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY27",
            revenue=125,
            pat=14,
            eps=2.8,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.event_type == "RESULTS"
    assert event.direction == "POSITIVE"
    assert event.source == "NSE_OFFICIAL_FILINGS"

    assert (
        event.metadata["comparison_method"]
        == "QOQ_FALLBACK"
    )

    assert 0.0 < event.confidence < 95.0


def test_qoq_fallback_confidence_is_discounted():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.confidence == 36.0


def test_yoy_is_primary_when_five_quarters_exist():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=110,
            pat=11,
            eps=2.1,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=115,
            pat=12,
            eps=2.2,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=200,
            pat=20,
            eps=4,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=130,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert (
        event.metadata["comparison_method"]
        == "YOY"
    )

    assert (
        event.metadata["comparison_period"]
        == "Q1FY26"
    )

    assert (
        event.metadata["qoq_comparison_period"]
        == "Q4FY26"
    )


def test_yoy_not_qoq_drives_direction():
    """
    Latest quarter is sharply down QoQ because Q4 was
    seasonally large, but strongly up versus same
    quarter last year.

    Catalyst direction should therefore follow YoY.
    """
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=120,
            pat=12,
            eps=2.4,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=140,
            pat=14,
            eps=2.8,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=250,
            pat=25,
            eps=5,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=130,
            pat=14,
            eps=2.8,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.direction == "POSITIVE"

    assert event.metadata["revenue_growth"] == 30.0
    assert round(
                event.metadata["profit_growth"],
                2,
            ) == 40.0
    assert round(
                event.metadata["eps_growth"],
                2,
            ) == 40.0

    assert event.metadata["qoq_revenue_growth"] < 0.0
    assert event.metadata["qoq_profit_growth"] < 0.0
    assert event.metadata["qoq_eps_growth"] < 0.0


def test_yoy_full_data_has_higher_confidence_than_qoq_fallback():
    qoq_payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    yoy_payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=105,
            pat=11,
            eps=2.1,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=110,
            pat=12,
            eps=2.2,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=115,
            pat=13,
            eps=2.3,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=130,
            pat=15,
            eps=3,
        ),
    )

    qoq_event = (
        financial_payload_to_catalyst_events(
            qoq_payload
        )[0]
    )

    yoy_event = (
        financial_payload_to_catalyst_events(
            yoy_payload
        )[0]
    )

    assert yoy_event.confidence > qoq_event.confidence
    assert yoy_event.confidence == 45.0


def test_negative_results_create_negative_event():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=20,
            eps=4,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=80,
            pat=12,
            eps=2.5,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.direction == "NEGATIVE"


def test_mixed_results_create_neutral_event():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=8,
            eps=2.05,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.direction == "NEUTRAL"


def test_growth_values_are_stored_in_metadata():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.metadata["revenue_growth"] == 20.0
    assert event.metadata["profit_growth"] == 50.0
    assert event.metadata["eps_growth"] == 50.0


def test_latest_period_is_used_for_event_identity():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY27",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert (
        event.event_id
        == "NSE_RESULTS:TEST:Q2FY27"
    )

    assert (
        event.metadata["latest_period"]
        == "Q2FY27"
    )

    assert (
        event.metadata["comparison_period"]
        == "Q1FY27"
    )


def test_source_timestamp_is_preserved():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert event.published_at == SOURCE_TIME


def test_partial_data_reduces_confidence():
    one_metric = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
        ),
    )

    two_metrics = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
        ),
    )

    full = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    one = (
        financial_payload_to_catalyst_events(
            one_metric
        )[0]
    )

    two = (
        financial_payload_to_catalyst_events(
            two_metrics
        )[0]
    )

    three = (
        financial_payload_to_catalyst_events(
            full
        )[0]
    )

    assert one.confidence < two.confidence
    assert two.confidence < three.confidence


def test_no_comparable_metrics_returns_no_event():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1"
        ),
        RawFinancialPeriod(
            period="Q2"
        ),
    )

    assert (
        financial_payload_to_catalyst_events(
            payload
        )
        == ()
    )


def test_adapter_marks_evidence_as_verified():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert (
        event.metadata["verified_source"]
        is True
    )

    assert (
        event.metadata["adapter_version"]
        == CATALYST_ADAPTER_VERSION
    )

    assert (
            CATALYST_ADAPTER_VERSION
            == "nse-financial-catalyst-v1.4.1"
        )


def test_financial_evidence_is_human_readable():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=100,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=120,
            pat=15,
            eps=3,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    evidence = event.metadata["evidence"]

    assert any(
        "Revenue" in reason
        and "change" in reason
        for reason in evidence
    )

    assert any(
        "PAT" in reason
        and "change" in reason
        for reason in evidence
    )

    assert any(
        "EPS" in reason
        and "change" in reason
        for reason in evidence
    )


def test_materiality_is_bounded():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1",
            revenue=1,
            pat=1,
            eps=1,
        ),
        RawFinancialPeriod(
            period="Q2",
            revenue=10000,
            pat=5000,
            eps=1000,
        ),
    )

    event = (
        financial_payload_to_catalyst_events(
            payload
        )[0]
    )

    assert 25.0 <= event.materiality <= 90.0
    
def test_operating_strength_can_offset_weak_pat():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            ebitda=10,
            ebit=8,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=110,
            ebitda=11,
            ebit=9,
            pat=11,
            eps=2.2,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=115,
            ebitda=12,
            ebit=10,
            pat=12,
            eps=2.4,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=120,
            ebitda=13,
            ebit=11,
            pat=13,
            eps=2.6,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=130,
            ebitda=16,
            ebit=14,
            pat=8,
            eps=1.6,
        ),
    )

    event = financial_payload_to_catalyst_events(
        payload
    )[0]

    assert (
        event.metadata["comparison_method"]
        == "YOY"
    )

    assert (
        event.metadata["operating_profit_growth"]
        > 0.0
    )

    assert (
        event.metadata["profit_growth"]
        < 0.0
    )

    assert (
        event.metadata["profit_divergence"]
        is True
    )

    assert (
        event.metadata[
            "possible_non_operating_distortion"
        ]
        is True
    )

    assert event.direction != "NEGATIVE"


def test_ebitda_is_preferred_over_ebit():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            ebitda=10,
            ebit=8,
            pat=9,
            eps=1.8,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=105,
            ebitda=11,
            ebit=9,
            pat=10,
            eps=2.0,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=110,
            ebitda=12,
            ebit=10,
            pat=11,
            eps=2.2,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=115,
            ebitda=13,
            ebit=11,
            pat=12,
            eps=2.4,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=130,
            ebitda=16,
            ebit=14,
            pat=14,
            eps=2.8,
        ),
    )

    event = financial_payload_to_catalyst_events(
        payload
    )[0]

    assert (
        event.metadata["operating_metric_used"]
        == "EBITDA"
    )

    assert (
        event.metadata["operating_profit_growth"]
        == event.metadata["ebitda_growth"]
    )


def test_operating_margin_expansion_is_captured():
    payload = _payload(
        RawFinancialPeriod(
            period="Q1FY26",
            revenue=100,
            ebitda=10,
            pat=10,
            eps=2,
        ),
        RawFinancialPeriod(
            period="Q2FY26",
            revenue=105,
            ebitda=11,
            pat=11,
            eps=2.2,
        ),
        RawFinancialPeriod(
            period="Q3FY26",
            revenue=110,
            ebitda=12,
            pat=12,
            eps=2.4,
        ),
        RawFinancialPeriod(
            period="Q4FY26",
            revenue=115,
            ebitda=13,
            pat=13,
            eps=2.6,
        ),
        RawFinancialPeriod(
            period="Q1FY27",
            revenue=120,
            ebitda=18,
            pat=14,
            eps=2.8,
        ),
    )

    event = financial_payload_to_catalyst_events(
        payload
    )[0]

    assert (
        event.metadata["latest_operating_margin"]
        >
        event.metadata["comparison_operating_margin"]
    )

    assert (
        event.metadata["operating_margin_change"]
        > 0.0
    )