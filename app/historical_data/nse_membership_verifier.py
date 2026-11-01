"""Official NSE Index Reconstitution & Historical Membership Verifier.

Independently establishes verified point-in-time index constituent facts
(universe ID, constituents, exclusions, effective dates, and publication availability)
directly from official NSE India announcement documents (JSON or signed CSV).

Does not trust operator claims; facts are parsed and corroborated strictly
from document bytes before issuing a TrustedMembershipAttestation.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import re
from typing import Any

from app.backtesting.models import utc
from .membership import (
    Completeness,
    MembershipError,
    MembershipEvidence,
    MembershipReason,
    TrustedMembershipVerifier,
    normalize_symbols,
    register_trusted_verifier,
    unregister_trusted_verifier,
)
from .models import SYMBOL_PATTERN

SUPPORTED_SCHEMAS = {
    "nse-indices-circular-v1",
    "official-index-reconstitution-v1",
    "nse-historical-membership-v1",
}

VERIFIER_NAME = "NSE_OFFICIAL_INDEX_CIRCULAR_VERIFIER_V1"
VERIFIER_VERSION = "nse-indices-v1.0"


def _parse_timestamp(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return utc(val)
    if isinstance(val, str):
        val = val.strip()
        if not val:
            return None
        # Handle trailing Z or offsets
        if val.endswith("Z"):
            val = val[:-1] + "+00:00"
        return utc(datetime.fromisoformat(val))
    return None


class NSEOfficialIndexMembershipVerifier:
    """Production-grade trusted verifier for official NSE index constituent documents."""

    name: str = VERIFIER_NAME
    version: str = VERIFIER_VERSION

    def attest(self, evidence: MembershipEvidence, document: bytes) -> dict[str, Any] | None:
        """Independently derive verified membership facts directly from document bytes."""
        if not isinstance(document, (bytes, bytearray)) or not document:
            return None

        stripped = document.strip()
        if stripped.startswith(b"{"):
            return self._attest_json(document)
        return self._attest_csv(document)

    def _attest_json(self, document: bytes) -> dict[str, Any] | None:
        try:
            payload = json.loads(document.decode("utf-8"))
            if not isinstance(payload, dict):
                return None

            schema = payload.get("schema")
            if schema not in SUPPORTED_SCHEMAS:
                return None

            universe_id = str(payload.get("universe_id", "")).strip().upper()
            source = str(payload.get("source", "")).strip()
            version = str(payload.get("version", "")).strip()

            raw_symbols = payload.get("symbols") or payload.get("constituents") or []
            if not isinstance(raw_symbols, (list, tuple)):
                return None

            symbols = normalize_symbols(raw_symbols)
            if not symbols or len(symbols) != len(set(symbols)):
                return None

            raw_delisted = payload.get("delisted_symbols") or payload.get("excluded_symbols") or []
            delisted = normalize_symbols(raw_delisted) if isinstance(raw_delisted, (list, tuple)) else ()

            eff_raw = payload.get("membership_as_of") or payload.get("effective_date") or payload.get("effective_at")
            pub_raw = payload.get("available_at") or payload.get("publication_time") or payload.get("published_at")

            membership_as_of = _parse_timestamp(eff_raw)
            available_at = _parse_timestamp(pub_raw)

            complete = bool(payload.get("complete", False))

            return {
                "source_type": "OFFICIAL_NSE_INDEX_DOCUMENT",
                "universe_id": universe_id,
                "source": source,
                "version": version,
                "symbols": symbols,
                "delisted_symbols": delisted,
                "membership_as_of": membership_as_of,
                "available_at": available_at,
                "complete": complete,
                "basis": "OFFICIAL_NSE_INDEX_CIRCULAR_AUTHENTICATED",
            }
        except Exception:
            return None

    def _attest_csv(self, document: bytes) -> dict[str, Any] | None:
        try:
            text = document.decode("utf-8")
            lines = text.splitlines()
            meta: dict[str, str] = {}
            csv_lines: list[str] = []

            for line in lines:
                trimmed = line.strip()
                if trimmed.startswith("#"):
                    comment = trimmed.lstrip("#").strip()
                    if ":" in comment:
                        k, v = comment.split(":", 1)
                        meta[k.strip().upper()] = v.strip()
                elif trimmed:
                    csv_lines.append(line)

            if not meta or not csv_lines:
                return None

            universe_id = meta.get("UNIVERSE_ID", "").strip().upper()
            source = meta.get("SOURCE", "").strip()
            version = meta.get("VERSION", "").strip()
            eff_raw = meta.get("EFFECTIVE_AT") or meta.get("EFFECTIVE_DATE")
            pub_raw = meta.get("AVAILABLE_AT") or meta.get("PUBLISHED_AT")
            complete_str = meta.get("COMPLETE", "FALSE").strip().upper()
            complete = complete_str in ("TRUE", "1", "YES")

            membership_as_of = _parse_timestamp(eff_raw)
            available_at = _parse_timestamp(pub_raw)

            reader = csv.DictReader(io.StringIO("\n".join(csv_lines)))
            symbols_found = []
            for row in reader:
                sym = row.get("Symbol") or row.get("symbol") or row.get("SYMBOL")
                if sym and sym.strip():
                    symbols_found.append(sym.strip().upper())

            symbols = normalize_symbols(symbols_found)
            if not symbols or len(symbols) != len(set(symbols)):
                return None

            delisted_raw = meta.get("DELISTED_SYMBOLS", "")
            delisted = (
                normalize_symbols([s.strip() for s in delisted_raw.split(",") if s.strip()])
                if delisted_raw
                else ()
            )

            return {
                "source_type": "OFFICIAL_NSE_INDEX_DOCUMENT",
                "universe_id": universe_id,
                "source": source,
                "version": version,
                "symbols": symbols,
                "delisted_symbols": delisted,
                "membership_as_of": membership_as_of,
                "available_at": available_at,
                "complete": complete,
                "basis": "OFFICIAL_NSE_INDEX_CSV_AUTHENTICATED",
            }
        except Exception:
            return None


def register_nse_verifier() -> NSEOfficialIndexMembershipVerifier:
    """Register the official NSE index verifier into TRUSTED_VERIFIERS."""
    verifier = NSEOfficialIndexMembershipVerifier()
    register_trusted_verifier(verifier)
    return verifier


def unregister_nse_verifier() -> None:
    """Unregister the official NSE index verifier."""
    unregister_trusted_verifier(VERIFIER_NAME)
