from __future__ import annotations

import re
from datetime import datetime, timezone
from difflib import SequenceMatcher

from app.catalysts.schemas import (
    ClassifiedAnnouncement,
)


DEDUPLICATOR_VERSION = "announcement-deduplicator-v1.3"

_BOILERPLATE = {
    "limited",
    "ltd",
    "company",
    "corporate",
    "announcement",
    "disclosure",
    "update",
    "updates",
    "intimation",
    "regulation",
    "regulations",
    "sebi",
    "nse",
    "bse",
}


def _normalized_words(
    item: ClassifiedAnnouncement,
) -> set[str]:

    announcement = item.announcement

    text = (
        f"{announcement.title or ''} "
        f"{announcement.normalized_text or ''}"
    ).lower()

    words = set(
        re.findall(
            r"[a-z0-9]+",
            text,
        )
    )

    return {
        word
        for word in words
        if (
            len(word) > 2
            and word not in _BOILERPLATE
        )
    }


def _same_day_window(
    left: datetime | None,
    right: datetime | None,
) -> bool:

    if left is None or right is None:
        return False

    try:
        delta = abs(
            (
                left - right
            ).total_seconds()
        )
    except TypeError:
        # Do not silently compare timezone-aware and naive values.
        return False

    return delta <= 36 * 60 * 60


def _values_compatible(
    left: ClassifiedAnnouncement,
    right: ClassifiedAnnouncement,
) -> bool:

    a = left.event_value
    b = right.event_value

    if a is None and b is None:
        return True

    if a is None or b is None:
        return False

    if max(a, b) <= 0:
        return False

    difference = abs(a - b) / max(a, b)

    return difference <= 0.03


def _text_similarity(
    left: ClassifiedAnnouncement,
    right: ClassifiedAnnouncement,
) -> float:

    left_words = _normalized_words(left)
    right_words = _normalized_words(right)

    if not left_words or not right_words:
        return 0.0

    intersection = len(
        left_words & right_words
    )

    union = len(
        left_words | right_words
    )

    jaccard = (
        intersection / union
        if union
        else 0.0
    )

    left_title = (
        left.announcement.title or ""
    ).lower()

    right_title = (
        right.announcement.title or ""
    ).lower()

    title_similarity = SequenceMatcher(
        None,
        left_title,
        right_title,
    ).ratio()

    return max(
        jaccard,
        title_similarity,
    )


def _same_event(
    left: ClassifiedAnnouncement,
    right: ClassifiedAnnouncement,
) -> bool:

    a = left.announcement
    b = right.announcement

    if a.symbol != b.symbol:
        return False

    if left.event_type != right.event_type:
        return False

    # Exact stable announcement identity.
    if (
        a.announcement_id
        and b.announcement_id
        and a.announcement_id
        == b.announcement_id
    ):
        return True

    # Generic titles may match even when attachments describe distinct orders.
    if (left.event_value is not None and right.event_value is not None
            and not _values_compatible(left, right)):
        return False

    same_content = (
        bool(a.dedupe_key)
        and bool(b.dedupe_key)
        and a.dedupe_key == b.dedupe_key
    )

    # Special case:
    # NSE/BSE may publish the same filing without a
    # usable timestamp. Identical normalized content
    # across different exchanges is sufficient here.
    #
    # Do NOT apply this to same-exchange records,
    # otherwise repeated genuine orders with generic
    # wording could be collapsed.
    if (
        a.exchange != b.exchange
        and same_content
        and (
            a.announcement_time is None
            or b.announcement_time is None
        )
    ):
        return True

    # For timestamped records, duplicates must belong
    # to the same filing window.
    if not _same_day_window(
        a.announcement_time,
        b.announcement_time,
    ):
        return False

    # Identical content inside the filing window.
    if same_content:
        return True

    similarity = _text_similarity(
        left,
        right,
    )

    if a.exchange != b.exchange:

        # When both exchanges provide monetary values,
        # they must agree.
        if (
            left.event_value is not None
            and right.event_value is not None
        ):
            if not _values_compatible(
                left,
                right,
            ):
                return False

            return similarity >= 0.35

        # One/both exchange summaries may omit value.
        # Require stronger textual evidence.
        return similarity >= 0.72

    # Same-exchange filings are deliberately treated
    # more conservatively because multiple genuine
    # orders may occur close together.

    if (
        (left.event_value is None)
        != (right.event_value is None)
    ):
        return False

    if (
        left.event_value is not None
        and right.event_value is not None
        and not _values_compatible(
            left,
            right,
        )
    ):
        return False

    return similarity >= 0.90

def _strength(
    item: ClassifiedAnnouncement,
) -> float:

    verified_bonus = (
        1.05
        if item.announcement.verified_source
        else 1.0
    )

    return (
        item.materiality
        * item.confidence
        * verified_bonus
    )

def _timestamp_key(
    value: datetime | None,
) -> float:

    if value is None:
        return float("-inf")

    if value.tzinfo is None:
        value = value.replace(
            tzinfo=timezone.utc
        )

    return value.timestamp()


def deduplicate_announcements(
    announcements: list[
        ClassifiedAnnouncement
    ],
) -> list[ClassifiedAnnouncement]:

    if not announcements:
        return []

    ordered = sorted(
        announcements,
        key=lambda item: _timestamp_key(
            item.announcement.announcement_time
        ),
    )

    clusters: list[
        list[ClassifiedAnnouncement]
    ] = []

    for item in ordered:

        matched_cluster = None

        for cluster in clusters:

            if any(
                _same_event(
                    item,
                    existing,
                )
                for existing in cluster
            ):
                matched_cluster = cluster
                break

        if matched_cluster is None:
            clusters.append(
                [item]
            )
        else:
            matched_cluster.append(
                item
            )

    selected: list[
        ClassifiedAnnouncement
    ] = []

    for cluster in clusters:

        strongest = max(
            cluster,
            key=_strength,
        )

        selected.append(
            strongest
        )

    selected.sort(
        key=lambda item: _timestamp_key(
            item.announcement.announcement_time
        ),
        reverse=True,
    )

    return selected
