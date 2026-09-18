from __future__ import annotations

import re
from typing import Iterable

from app.catalysts.schemas import (
    ClassifiedAnnouncement,
    NormalizedAnnouncement,
)


ANNOUNCEMENT_CLASSIFIER_VERSION = (
    "announcement-classifier-v1.3"
)

MATERIALITY_POLICY_VERSION = (
    "announcement-materiality-v1.3"
)

EVENT_PATTERNS: tuple[
    tuple[str, tuple[str, ...]],
    ...
] = (
    (
        "ORDER_CANCELLATION",
        (
            r"\border\s+(?:has\s+been\s+)?cancel(?:led|ed)\b",
            r"\bcancellation\s+of\s+(?:the\s+)?order\b",
            r"\bcontract\s+(?:has\s+been\s+)?terminated\b",
            r"\btermination\s+of\s+(?:the\s+)?contract\b",
            r"\border\s+(?:has\s+been\s+)?terminated\b",
            r"\bwork\s+order\s+(?:has\s+been\s+)?cancel(?:led|ed)\b",
            r"\border\s+value\s+(?:has\s+been\s+)?reduced\b",
            r"\breduction\s+in\s+(?:the\s+)?order\s+value\b",
        ),
    ),
    (
        "ORDER_CONTRACT",
        (
            r"\bbagging[/\s-]*receiving\s+of\s+orders?[/\s-]*contracts?\b",
            r"\breceiv(?:e|es|ed|ing)\s+(?:an?\s+)?orders?\b",
            r"\border\s+(?:has\s+been\s+)?received\b",
            r"\bnew\s+orders?\s+(?:received|secured|won)\b",
            r"\bsecured\s+(?:an?\s+)?orders?\b",
            r"\bwon\s+(?:an?\s+)?orders?\b",
            r"\bawarded\s+(?:an?\s+)?contracts?\b",
            r"\bcontract\s+(?:has\s+been\s+)?awarded\b",
            r"\bawarded\s+(?:an?\s+)?work\s+orders?\b",
            r"\bwork\s+orders?\s+(?:received|awarded|secured)\b",
            r"\bletter\s+of\s+award\b",
            r"\bnotification\s+of\s+award\b",
            r"\bcontract\s+win\b",
            r"\border\s+win\b",
            r"\bproject\s+awarded\b",
        ),
    ),
    (
        "CAPACITY_EXPANSION",
        (
            r"\bcapacity\s+expansion\b",
            r"\bexpand(?:ing|ed|s)?\s+(?:its\s+)?capacity\b",
            r"\bcapacity\s+(?:has\s+been\s+)?increased\b",
            r"\bcapacity\s+addition\b",
        ),
    ),
    (
        "NEW_PLANT_FACILITY",
        (
            r"\bnew\s+(?:manufacturing\s+)?(?:plant|facility)\b",
            r"\bcommission(?:ed|ing)\s+(?:a\s+)?(?:new\s+)?(?:plant|facility)\b",
            r"\bcommercial\s+production\s+(?:has\s+)?commenced\b",
        ),
    ),
    (
        "REGULATORY_APPROVAL",
        (
            r"\breceived\s+(?:regulatory\s+)?approval\b",
            r"\bregulatory\s+approval\s+(?:received|granted)\b",
            r"\bapproval\s+(?:has\s+been\s+)?granted\b",
        ),
    ),
    (
        "REGULATORY_SETBACK",
        (
            r"\bregulatory\s+(?:rejection|setback)\b",
            r"\bapproval\s+(?:has\s+been\s+)?rejected\b",
            r"\bapplication\s+(?:has\s+been\s+)?rejected\b",
        ),
    ),
    (
        "PARTNERSHIP_JV",
        (
            r"\bstrategic\s+(?:partnership|alliance|collaboration)\b",
            r"\bstrategic\s+intent\s+to\s+partner\b",
            r"\bjoint\s+venture\b",
            r"\bentered\s+into\s+(?:a\s+)?(?:partnership|collaboration)\b",
            r"\bpartner\s+and\s+develop\b",
        ),
    ),
    (
        "ACQUISITION_MERGER",
        (
            r"\bentered\s+into\s+(?:an?\s+)?agreement\s+to\s+acquire\b",
            r"\bcompleted\s+(?:the\s+)?acquisition\b",
            r"\bacquisition\s+of\s+(?:a\s+)?(?:company|business|stake)\b",
            r"\bmerger\s+(?:with|of)\b",
            r"\bmerged\s+with\b",
        ),
    ),
    (
        "DIVESTMENT",
        (
            r"\bdivest(?:ment|ed|ing)?\b",
            r"\bsale\s+of\s+(?:its\s+)?stake\b",
            r"\bdisposal\s+of\s+(?:a\s+)?(?:business|subsidiary|stake)\b",
        ),
    ),
    (
        "NEW_PRODUCT_LAUNCH",
        (
            r"\bnew\s+product\s+launch\b",
            r"\blaunch(?:ed|es|ing)?\s+(?:a\s+)?new\s+product\b",
        ),
    ),
    (
        "MANAGEMENT_GUIDANCE",
        (
            r"\bmanagement\s+guidance\b",
            r"\brevenue\s+guidance\b",
            r"\bmargin\s+guidance\b",
            r"\bguidance\s+(?:raised|increased|revised|cut|reduced)\b",
        ),
    ),
    (
        "FUND_RAISE",
        (
            r"\bfund\s+rais(?:e|ing)\b",
            r"\bqualified\s+institutions?\s+placement\b",
            r"\bqualified\s+institutional\s+placement\b",
            r"\bright(?:s)?\s+issue\b",
        ),
    ),
    (
        "CORPORATE_ACTION",
        (
            r"\bbonus\s+(?:issue|shares?)\b",
            r"\bstock\s+split\b",
            r"\bshare\s+split\b",
            r"\bbuyback\b",
        ),
    ),
)


DEFAULT_POSITIVE = {
    "ORDER_CONTRACT",
    "CAPACITY_EXPANSION",
    "NEW_PLANT_FACILITY",
    "REGULATORY_APPROVAL",
    "NEW_PRODUCT_LAUNCH",
}

DEFAULT_NEGATIVE = {
    "ORDER_CANCELLATION",
    "REGULATORY_SETBACK",
}


BASE_MATERIALITY = {
    "ORDER_CONTRACT": 55.0,
    "ORDER_CANCELLATION": 60.0,
    "CAPACITY_EXPANSION": 60.0,
    "NEW_PLANT_FACILITY": 65.0,
    "NEW_PRODUCT_LAUNCH": 45.0,
    "REGULATORY_APPROVAL": 60.0,
    "REGULATORY_SETBACK": 65.0,
    "PARTNERSHIP_JV": 45.0,
    "ACQUISITION_MERGER": 65.0,
    "DIVESTMENT": 55.0,
    "MANAGEMENT_GUIDANCE": 55.0,
    "FUND_RAISE": 50.0,
    "CORPORATE_ACTION": 40.0,
    "OTHER_MATERIAL_EVENT": 20.0,
}


ROUTINE_PATTERNS = (
    r"\banalysts?[/\s-]*institutional\s+investor\s+meet",
    r"\binstitutional\s+investors?['\s-]*meeting\b",
    r"\binvestor\s+meet\b",
    r"\bconference\s+call\b",
    r"\bcon[.\s-]*call\b",
    r"\btrading\s+window\b",
    r"\bcopy\s+of\s+newspaper\s+publication\b",
    r"\bnewspaper\s+(?:publication|clippings?)\b",
    r"\bshareholders?\s+meeting\b",
    r"\bpostal\s+ballot\b",
    r"\bscrutini[sz]er(?:'s)?\s+report\b",
    r"\bnotice\s+of\s+(?:the\s+)?(?:annual\s+general\s+meeting|agm|egm)\b",
)


RESULTS_PATTERNS = (
    r"\bfinancial\s+results?\b",
    r"\bquarterly\s+results?\b",
    r"\bannual\s+results?\b",
    r"\bunaudited\s+financial\b",
    r"\baudited\s+financial\b",
    r"\bintegrated\s+filing\s*[-:]?\s*financial\b",
    r"\bregulation\s+33\b",
)


TAKEOVER_DISCLOSURE_PATTERNS = (
    r"\bdisclosure\s+under\s+sebi\s+takeover\s+regulations\b",
    r"\bsebi.*substantial\s+acquisition\s+of\s+shares.*takeovers\b",
    r"\bsast\b",
)


ORDER_VALUE_PATTERN = re.compile(
    r"""
    (?:
        rs\.?
        |inr
        |₹
    )
    \s*
    (?P<value>
        \d[\d,]*
        (?:\.\d+)?
    )
    \s*
    (?P<unit>
        crore
        |crores
        |cr\.?
        |lakh
        |lakhs
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


ORDER_CONTEXT = re.compile(
    r"""
    \b(
        order
        |orders
        |contract
        |contracts
        |project
        |projects
        |work\s+order
        |letter\s+of\s+award
        |award
        |deal
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _text(
    announcement: NormalizedAnnouncement,
) -> str:
    return " ".join(
        (
            announcement.title or "",
            announcement.normalized_text or "",
            announcement.category or "",
            announcement.subcategory or "",
        )
    ).lower()


def _matches_any(
    text: str,
    patterns: Iterable[str],
) -> bool:
    return any(
        re.search(
            pattern,
            text,
            re.IGNORECASE,
        )
        for pattern in patterns
    )


def is_results_related(
    announcement: NormalizedAnnouncement,
) -> bool:
    return _matches_any(
        _text(announcement),
        RESULTS_PATTERNS,
    )


def is_routine_announcement(
    announcement: NormalizedAnnouncement,
) -> bool:
    return _matches_any(
        _text(announcement),
        ROUTINE_PATTERNS,
    )


def _is_takeover_disclosure(
    text: str,
) -> bool:
    return _matches_any(
        text,
        TAKEOVER_DISCLOSURE_PATTERNS,
    )


def _match_event(
    text: str,
) -> tuple[str, list[str]]:

    if _is_takeover_disclosure(text):
        return (
            "OTHER_MATERIAL_EVENT",
            ["TAKEOVER_DISCLOSURE_FAIL_CLOSED"],
        )

    for event_type, patterns in EVENT_PATTERNS:
        matches = [
            pattern
            for pattern in patterns
            if re.search(
                pattern,
                text,
                re.IGNORECASE,
            )
        ]

        if matches:
            return event_type, matches

    return (
        "OTHER_MATERIAL_EVENT",
        [],
    )


def _direction(
    event_type: str,
) -> str:
    if event_type in DEFAULT_POSITIVE:
        return "POSITIVE"

    if event_type in DEFAULT_NEGATIVE:
        return "NEGATIVE"

    return "NEUTRAL"


def _extract_event_value(
    text: str,
    event_type: str,
) -> tuple[
    float | None,
    str | None,
]:

    if event_type not in {
        "ORDER_CONTRACT",
        "ORDER_CANCELLATION",
    }:
        return None, None

    candidates: list[
        tuple[int, float]
    ] = []

    for match in ORDER_VALUE_PATTERN.finditer(
        text
    ):
        start = max(
            0,
            match.start() - 100,
        )

        end = min(
            len(text),
            match.end() + 100,
        )

        context = text[start:end]

        if not ORDER_CONTEXT.search(context):
            continue

        raw_value = (
            match.group("value")
            .replace(",", "")
        )

        try:
            value = float(raw_value)
        except ValueError:
            continue

        unit = (
            match.group("unit")
            .lower()
            .replace(".", "")
        )

        if unit.startswith("lakh"):
            value /= 100.0

        candidates.append(
            (
                match.start(),
                value,
            )
        )

    if not candidates:
        return None, None

    # Multiple amounts can appear in a filing.
    # Until attachment-level semantic parsing exists,
    # use the largest order-context amount rather than
    # summing values and risking double counting.
    value = max(
        item[1]
        for item in candidates
    )

    return value, "INR_CRORE"


def _relative_materiality_adjustment(
    event_value_crore: float | None,
    annual_revenue_crore: float | None,
) -> tuple[
    float,
    float | None,
]:

    if (
        event_value_crore is None
        or annual_revenue_crore is None
        or annual_revenue_crore <= 0
    ):
        return 0.0, None

    ratio = (
        event_value_crore
        / annual_revenue_crore
    )

    percentage = ratio * 100.0

    if percentage >= 20.0:
        adjustment = 30.0
    elif percentage >= 10.0:
        adjustment = 25.0
    elif percentage >= 5.0:
        adjustment = 18.0
    elif percentage >= 3.0:
        adjustment = 12.0
    elif percentage >= 1.0:
        adjustment = 6.0
    elif percentage < 0.5:
        adjustment = -8.0
    else:
        adjustment = 0.0

    return adjustment, ratio


def classify_announcement(
    announcement: NormalizedAnnouncement,
    *,
    annual_revenue_crore: float | None = None,
    enriched_event_value_crore: float | None = None,
    enriched_currency: str | None = None,
    enriched_counterparty: str | None = None,
    enrichment_metadata: dict | None = None,
) -> ClassifiedAnnouncement:
    
    text = _text(announcement)

    event_type, evidence = (
        _match_event(text)
    )

    direction = _direction(
        event_type
    )

    event_value, currency = (
        _extract_event_value(
            text,
            event_type,
        )
    )
    
    summary_event_value = event_value
    attachment_value_status = "NOT_AVAILABLE"

    if (
        event_type
        in {
            "ORDER_CONTRACT",
            "ORDER_CANCELLATION",
        }
        and enriched_event_value_crore
        is not None
    ):
        if summary_event_value is None:
            event_value = enriched_event_value_crore
            currency = (
                enriched_currency
                or "INR_CRORE"
            )
            attachment_value_status = (
                "ENRICHED_FROM_ATTACHMENT"
            )

        elif max(
            summary_event_value,
            enriched_event_value_crore,
        ) > 0:
            difference = (
                abs(
                    summary_event_value
                    - enriched_event_value_crore
                )
                / max(
                    summary_event_value,
                    enriched_event_value_crore,
                )
            )

            if difference <= 0.03:
                attachment_value_status = (
                    "VERIFIED_BY_ATTACHMENT"
                )
            else:
                # Fail closed:
                # preserve verified exchange-summary value.
                attachment_value_status = (
                    "ATTACHMENT_VALUE_CONFLICT"
                )
    
    
    base_materiality = (
        BASE_MATERIALITY.get(
            event_type,
            20.0,
        )
    )

    (
        relative_adjustment,
        revenue_ratio,
    ) = _relative_materiality_adjustment(
        event_value,
        annual_revenue_crore,
    )

    materiality = max(
        0.0,
        min(
            100.0,
            base_materiality
            + relative_adjustment,
        ),
    )

    vote_eligible = (
        event_type
        != "OTHER_MATERIAL_EVENT"
    )

    if (
        event_type
        in {
            "ORDER_CONTRACT",
            "ORDER_CANCELLATION",
        }
        and event_value is None
    ):
        # The exchange has verified the existence of
        # the order, but API summary may omit its size.
        # Keep the event while reducing confidence.
        confidence = 72.0
        evidence_quality = (
            "VERIFIED_EVENT_VALUE_UNAVAILABLE"
        )
    elif event_type == "OTHER_MATERIAL_EVENT":
        confidence = 50.0
        evidence_quality = (
            "UNCLASSIFIED_FAIL_CLOSED"
        )
    else:
        confidence = 82.0
        evidence_quality = (
            "VERIFIED_EXCHANGE_TEXT"
        )

    return ClassifiedAnnouncement(
        announcement=announcement,
        event_type=event_type,
        direction=direction,
        materiality=round(
            materiality,
            4,
        ),
        confidence=confidence,
        classification_evidence=evidence,
        event_value=event_value,
        currency=currency,
        counterparty=enriched_counterparty,
        metadata={
            "classifier_version": (
                ANNOUNCEMENT_CLASSIFIER_VERSION
            ),
            "materiality_policy_version": (
                MATERIALITY_POLICY_VERSION
            ),
            "base_materiality": (
                base_materiality
            ),
            "relative_materiality_adjustment": (
                relative_adjustment
            ),
            "annual_revenue_crore": (
                annual_revenue_crore
            ),
            "event_value_to_revenue_ratio": (
                revenue_ratio
            ),
            "relative_materiality_available": (
                revenue_ratio is not None
            ),
            "catalyst_vote_eligible": (
                vote_eligible
            ),
            "evidence_quality": (
                evidence_quality
            ),
            "requires_attachment_enrichment": (
                vote_eligible
                and event_type
                in {
                    "ORDER_CONTRACT",
                    "ORDER_CANCELLATION",
                }
                and event_value is None
                and bool(
                    announcement.attachment_url
                )
            ),
            
            "summary_event_value_crore": (
                summary_event_value
            ),
            "attachment_value_status": (
                attachment_value_status
            ),
        
            "attachment_enrichment": (
                dict(
                    enrichment_metadata
                    or {}
                )
            ),
        },
    )