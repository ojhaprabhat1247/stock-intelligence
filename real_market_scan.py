import argparse
import json
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from app.analysis.market_scan_runner import run_market_scan


DEFAULT_CAPITAL = 100000.0
DEFAULT_RISK_PERCENT = 1.0
DEFAULT_PROVIDER = "ANGEL_ONE"

OUTPUT_DIR = Path("real_scan_outputs")


def make_json_safe(value: Any) -> Any:
    """
    Recursively convert scan output into JSON-safe values.

    Handles:
    - dataclasses / model-like objects
    - Enum
    - datetime / date
    - dict
    - list / tuple / set
    - Path
    """

    if value is None:
        return None

    if isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, (datetime, date)):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dict):
        return {
            str(key): make_json_safe(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        return [
            make_json_safe(item)
            for item in value
        ]

    if hasattr(value, "to_dict"):
        try:
            return make_json_safe(
                value.to_dict()
            )
        except Exception:
            pass

    if hasattr(value, "as_dict"):
        try:
            return make_json_safe(
                value.as_dict()
            )
        except Exception:
            pass

    if hasattr(value, "__dict__"):
        return {
            str(key): make_json_safe(item)
            for key, item
            in vars(value).items()
            if not str(key).startswith("_")
        }

    return str(value)


def parse_arguments():
    parser = argparse.ArgumentParser(
        description=(
            "Run end-to-end real market validation "
            "using Stock Intelligence."
        )
    )

    parser.add_argument(
        "symbols",
        nargs="+",
        help=(
            "NSE symbols. Example: "
            "RELIANCE TCS INFY"
        ),
    )

    parser.add_argument(
        "--capital",
        type=float,
        default=DEFAULT_CAPITAL,
        help=(
            "Portfolio capital. "
            f"Default: {DEFAULT_CAPITAL}"
        ),
    )

    parser.add_argument(
        "--risk",
        type=float,
        default=DEFAULT_RISK_PERCENT,
        help=(
            "Risk percentage per position. "
            f"Default: {DEFAULT_RISK_PERCENT}"
        ),
    )

    parser.add_argument(
        "--provider",
        default=DEFAULT_PROVIDER,
        help=(
            "Market-data provider. "
            f"Default: {DEFAULT_PROVIDER}"
        ),
    )

    parser.add_argument(
        "--period",
        default="1y",
        help="Historical period. Default: 1y",
    )

    parser.add_argument(
        "--interval",
        default="1d",
        help="Historical interval. Default: 1d",
    )

    parser.add_argument(
        "--no-fundamentals",
        action="store_true",
        help=(
            "Disable official fundamental "
            "intelligence."
        ),
    )

    parser.add_argument("--deep-attachments", action="store_true",
                        help="Enrich order PDFs; requires exactly one selected stock.")
    return parser.parse_args()


def print_header(
    symbols: list[str],
    provider: str,
    capital: float,
    risk_percent: float,
    use_fundamentals: bool,
):
    print("=" * 80)
    print("STOCK INTELLIGENCE — REAL END-TO-END VALIDATION")
    print("=" * 80)

    print(
        "Symbols      :",
        ", ".join(symbols),
    )

    print(
        "Provider     :",
        provider,
    )

    print(
        "Capital      :",
        capital,
    )

    print(
        "Risk %       :",
        risk_percent,
    )

    print(
        "Fundamentals :",
        use_fundamentals,
    )

    print("=" * 80)


def save_result(
    result: dict,
    symbols: list[str],
) -> Path:

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    symbol_part = "_".join(
        symbol.upper()
        for symbol in symbols
    )

    path = OUTPUT_DIR / (
        f"{symbol_part}_{timestamp}.json"
    )

    safe_result = make_json_safe(
        result
    )

    with path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            safe_result,
            file,
            indent=2,
            ensure_ascii=False,
        )

    return path


def main():

    args = parse_arguments()

    symbols = [
        symbol.strip().upper()
        for symbol in args.symbols
        if symbol.strip()
    ]

    if not symbols:
        raise ValueError(
            "At least one valid symbol is required."
        )

    use_fundamentals = (
        not args.no_fundamentals
    )

    print_header(
        symbols=symbols,
        provider=args.provider,
        capital=args.capital,
        risk_percent=args.risk,
        use_fundamentals=use_fundamentals,
    )

    print()
    print(
        "Running real market intelligence pipeline..."
    )
    print()

    result = run_market_scan(
        symbols=symbols,
        capital=args.capital,
        risk_percent=args.risk,
        period=args.period,
        interval=args.interval,
        provider=args.provider,
        use_fundamentals=use_fundamentals,
        use_announcements=True,
        deep_attachments=args.deep_attachments,
    )

    output_path = save_result(
        result=result,
        symbols=symbols,
    )

    safe_result = make_json_safe(
        result
    )

    print()
    print("=" * 80)
    print("REAL SCAN RESULT")
    print("=" * 80)

    print(
        json.dumps(
            safe_result,
            indent=2,
            ensure_ascii=False,
        )
    )

    print()
    print("=" * 80)
    print("VALIDATION OUTPUT SAVED")
    print("=" * 80)

    print(
        "File:",
        output_path.resolve(),
    )


if __name__ == "__main__":
    main()
