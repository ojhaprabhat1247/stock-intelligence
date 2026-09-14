import json
from pathlib import Path
from typing import Any


CACHE_DIR = Path("storage") / "exchange_calendars"


def ensure_cache_directory() -> None:
    CACHE_DIR.mkdir(
        parents=True,
        exist_ok=True
    )


def get_calendar_file(exchange: str) -> Path:
    exchange = exchange.strip().upper()

    if not exchange:
        raise ValueError("Exchange cannot be empty.")

    ensure_cache_directory()

    return CACHE_DIR / f"{exchange.lower()}_calendar.json"


def save_calendar(
    exchange: str,
    calendar_data: dict[str, Any]
) -> None:

    file_path = get_calendar_file(exchange)

    with open(
        file_path,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(
            calendar_data,
            file,
            indent=4,
            ensure_ascii=False
        )


def load_calendar(
    exchange: str
) -> dict[str, Any] | None:

    file_path = get_calendar_file(exchange)

    if not file_path.exists():
        return None

    with open(
        file_path,
        "r",
        encoding="utf-8"
    ) as file:
        return json.load(file)