from datetime import datetime
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


def build_calendar_payload(
    exchange: str,
    year: int,
    holidays: list[str],
    special_sessions: list[dict],
    source: str,
    verification_status: str = "UNVERIFIED"
) -> dict:

    exchange = exchange.strip().upper()
    verification_status = verification_status.strip().upper()

    if exchange not in {"NSE", "BSE"}:
        raise ValueError("Exchange must be NSE or BSE.")

    if year < 2000:
        raise ValueError("Invalid calendar year.")

    if not source.strip():
        raise ValueError("Calendar source cannot be empty.")

    if verification_status not in {
        "UNVERIFIED",
        "VERIFIED"
    }:
        raise ValueError(
            "verification_status must be "
            "UNVERIFIED or VERIFIED."
        )

    now = datetime.now(IST).isoformat()

    return {
        "schema_version": 1,
        "exchange": exchange,
        "market": "EQUITY",
        "year": year,
        "holidays": holidays,
        "special_sessions": special_sessions,
        "source": source.strip(),
        "fetched_at": now,
        "verification_status": verification_status,
        "verified_at": (
            now
            if verification_status == "VERIFIED"
            else None
        )
    }