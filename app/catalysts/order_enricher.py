from __future__ import annotations

import re
from dataclasses import dataclass


ORDER_ENRICHER_VERSION = "order-enricher-v1.3"


_AMOUNT = re.compile(
    r"""
    (?:
        ₹
        |rs\.?
        |inr
    )
    \s*
    (?P<value>
        \d[\d,]*
        (?:\.\d+)?
    )
    \s*
    (?P<unit>
        crore(?:s)?
        |cr\.?
        |lakh(?:s)?
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


_ORDER_WORD = re.compile(
    r"""
    \b(
        order
        |orders
        |contract
        |contracts
        |work\s+order
        |letter\s+of\s+award
        |notification\s+of\s+award
        |project
        |award
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


_COUNTERPARTY_PATTERNS = (
    re.compile(
        r"(?:order|contract)\s+"
        r"(?:from|by)\s+"
        r"([A-Z][A-Za-z0-9&.,()' -]{2,100})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:awarded\s+by|received\s+from)\s+"
        r"([A-Z][A-Za-z0-9&.,()' -]{2,100})",
        re.IGNORECASE,
    ),
)


_DURATION_PATTERNS = (
    re.compile(
        r"(?:execution|completion|contract)\s+"
        r"(?:period|timeline|duration)"
        r"\s*(?:is|of|:|-)?\s*"
        r"([^.;\n]{2,80})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:to\s+be\s+completed|"
        r"to\s+be\s+executed)\s+"
        r"(?:within|in)\s+"
        r"([^.;\n]{2,60})",
        re.IGNORECASE,
    ),
)


@dataclass(frozen=True)
class OrderEnrichment:
    event_value_crore: float | None = None
    currency: str | None = None
    counterparty: str | None = None
    execution_period: str | None = None
    evidence_text: str | None = None


def _clean_capture(
    value: str | None,
) -> str | None:

    if not value:
        return None

    value = re.sub(
        r"\s+",
        " ",
        value,
    ).strip(" :-,.;")

    if len(value) < 2:
        return None

    return value[:120]


def _amount_candidates(
    text: str,
) -> list[
    tuple[float, str]
]:

    candidates: list[
        tuple[float, str]
    ] = []

    for match in _AMOUNT.finditer(
        text
    ):
        start = max(
            0,
            match.start() - 180,
        )

        end = min(
            len(text),
            match.end() + 180,
        )

        context = text[start:end]

        if not _ORDER_WORD.search(
            context
        ):
            continue

        raw = (
            match.group("value")
            .replace(",", "")
        )

        try:
            value = float(raw)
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
                value,
                re.sub(
                    r"\s+",
                    " ",
                    context,
                ).strip(),
            )
        )

    return candidates


def extract_order_enrichment(
    text: str,
) -> OrderEnrichment:

    if not isinstance(text, str):
        return OrderEnrichment()

    normalized = re.sub(
        r"\s+",
        " ",
        text,
    ).strip()

    if not normalized:
        return OrderEnrichment()

    candidates = _amount_candidates(
        normalized
    )

    value = None
    evidence = None

    if candidates:
        # Conservative policy:
        # do not sum multiple amounts because a filing may
        # contain total + component values.
        value, evidence = max(
            candidates,
            key=lambda item: item[0],
        )

    counterparty = None

    for pattern in _COUNTERPARTY_PATTERNS:
        match = pattern.search(
            normalized
        )

        if match:
            counterparty = _clean_capture(
                match.group(1)
            )
            break

    execution_period = None

    for pattern in _DURATION_PATTERNS:
        match = pattern.search(
            normalized
        )

        if match:
            execution_period = _clean_capture(
                match.group(1)
            )
            break

    return OrderEnrichment(
        event_value_crore=value,
        currency=(
            "INR_CRORE"
            if value is not None
            else None
        ),
        counterparty=counterparty,
        execution_period=execution_period,
        evidence_text=(
            evidence[:500]
            if evidence
            else None
        ),
    )