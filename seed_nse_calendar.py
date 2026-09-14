from app.data.calendar_updater import build_calendar_payload
from app.data.calendar_cache import save_calendar
from app.data.calendar_service import get_calendar


NSE_2026_HOLIDAYS = [
    {"date": "2026-01-15", "description": "Municipal Corporation Election in Maharashtra"},
    {"date": "2026-01-26", "description": "Republic Day"},
    {"date": "2026-02-19", "description": "Chhatrapati Shivaji Maharaj Jayanti"},
    {"date": "2026-03-03", "description": "Holi (Second Day)"},
    {"date": "2026-03-19", "description": "Gudhi Padwa"},
    {"date": "2026-03-26", "description": "Ram Navami"},
    {"date": "2026-03-31", "description": "Mahavir Jayanti"},
    {"date": "2026-04-01", "description": "Annual Bank Closing"},
    {"date": "2026-04-03", "description": "Good Friday"},
    {"date": "2026-04-14", "description": "Dr. Babasaheb Ambedkar Jayanti"},
    {"date": "2026-05-01", "description": "Maharashtra Din / Buddha Pournima"},
    {"date": "2026-05-28", "description": "Bakri ID (Id-Uz-Zuha)"},
    {"date": "2026-06-26", "description": "Muharram"},
    {"date": "2026-08-26", "description": "Id-E-Milad"},
    {"date": "2026-09-14", "description": "Ganesh Chaturthi"},
    {"date": "2026-10-02", "description": "Mahatma Gandhi Jayanti"},
    {"date": "2026-10-20", "description": "Dussehra"},
    {"date": "2026-11-10", "description": "Diwali (Bali Pratipada)"},
    {"date": "2026-11-24", "description": "Guru Nanak Jayanti"},
    {"date": "2026-12-25", "description": "Christmas"},
]


NSE_2026_SPECIAL_SESSIONS = [
    {
        "date": "2026-11-08",
        "type": "MUHURAT_TRADING",
        "description": "Diwali Laxmi Pujan - Muhurat Trading",
        "open_time": None,
        "close_time": None
    }
]


def main():
    payload = build_calendar_payload(
        exchange="NSE",
        year=2026,
        holidays=NSE_2026_HOLIDAYS,
        special_sessions=NSE_2026_SPECIAL_SESSIONS,
        source="NSE_OFFICIAL_CALENDAR_MANUAL_SEED",
        verification_status="VERIFIED"
    )

    save_calendar("NSE", payload)

    calendar = get_calendar("NSE", 2026)

    print("NSE calendar created successfully.")
    print(f"Year             : {calendar['year']}")
    print(f"Holidays         : {len(calendar['holidays'])}")
    print(
        f"Special Sessions : "
        f"{len(calendar['special_sessions'])}"
    )
    print(
        f"Status           : "
        f"{calendar['verification_status']}"
    )


if __name__ == "__main__":
    main()