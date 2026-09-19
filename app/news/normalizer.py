"""Strict bounded normalization before hashing, arithmetic or grouping."""
from dataclasses import fields, replace
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.parse import urlsplit, urlunsplit

from app.news.models import (
    AffectedEntity, CATEGORIES, HORIZONS, Lifecycle, NewsClaim, NewsItem,
    Relationship, Verification,
)

MAX_TEXT = 8192
MAX_CLAIMS = 16
MAX_ENTITIES = 8
SOURCE_CLASSES = ("PRIMARY", "ESTABLISHED", "SECONDARY", "UNKNOWN")


class InvalidNews(ValueError):
    pass


def utc(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    try:
        return value.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None


def text(value, *, required=False, limit=MAX_TEXT):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise InvalidNews("INVALID_TEXT")
    if any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise InvalidNews("INVALID_TEXT")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise InvalidNews("INVALID_UNICODE")
    return value.strip()


def choice(value, choices):
    value = text(value, required=True, limit=80)
    if value not in choices:
        raise InvalidNews("INVALID_ENUM")
    return value


def sequence(value, limit):
    if not isinstance(value, (list, tuple)) or len(value) > limit:
        raise InvalidNews("INVALID_COLLECTION")
    return value


def mapping(value, cls):
    if isinstance(value, cls):
        return {f.name: getattr(value, f.name) for f in fields(cls)}
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value):
        raise InvalidNews("INVALID_RECORD")
    return value


def boolean(value):
    if type(value) is not bool:
        raise InvalidNews("INVALID_BOOLEAN")
    return value


def safe_url(value):
    if value is None:
        return None
    value = text(value, required=True, limit=2048)
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.port not in (None, 443)):
            raise InvalidNews("INVALID_URL")
    except ValueError as error:
        raise InvalidNews("INVALID_URL") from error
    # Never fetch URLs; strip query/fragment (tracking and credential parameters).
    return urlunsplit(("https", parsed.hostname.lower(), parsed.path, "", ""))


def normalize_entity(value):
    data = mapping(value, AffectedEntity)
    normalized = {f.name: text(data.get(f.name), limit=512)
                  for f in fields(AffectedEntity) if f.name != "role"}
    normalized["role"] = choice(data.get("role", "UNKNOWN"),
        ("DIRECT", "CUSTOMER", "SUPPLIER", "SUBSIDIARY", "PARENT", "UNKNOWN"))
    if not any(normalized[k] for k in ("company_id", "security_id", "symbol", "alias")):
        raise InvalidNews("ENTITY_IDENTIFIER_MISSING")
    return AffectedEntity(**normalized)


def normalize_claim(value):
    data = mapping(value, NewsClaim)
    out = {}
    enums = {"category": CATEGORIES, "verification": tuple(v.value for v in Verification),
             "lifecycle": tuple(v.value for v in Lifecycle),
             "relationship": tuple(v.value for v in Relationship),
             "verification_source_class": SOURCE_CLASSES,
             "materiality": ("SMALL", "MODERATE", "HIGH", "UNKNOWN")}
    if "claim_id" not in data:
        raise InvalidNews("CLAIM_ID_MISSING")
    defaults = NewsClaim(None)
    for f in fields(NewsClaim):
        value = data.get(f.name, getattr(defaults, f.name))
        if f.name in enums:
            out[f.name] = choice(value, enums[f.name])
        elif f.name == "structured":
            out[f.name] = boolean(value)
        elif f.name == "entities":
            out[f.name] = tuple(normalize_entity(v) for v in sequence(value, MAX_ENTITIES))
        elif f.name == "horizons":
            out[f.name] = tuple(sorted(set(choice(v, HORIZONS) for v in sequence(value, 3))))
        else:
            out[f.name] = text(value, required=f.name in {"claim_id", "effect"}, limit=1024)
    return NewsClaim(**out)


def content_digest(item):
    """Hash exact normalized version content, including structured claim facts."""
    from dataclasses import asdict
    payload = {"title": item.title, "summary": item.summary,
               "claims": [asdict(c) for c in item.claims]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def normalize_item(value, provider_id):
    data = mapping(value, NewsItem)
    out = {}
    defaults = NewsItem("", "", "", "", None)
    for f in fields(NewsItem):
        value = data.get(f.name, getattr(defaults, f.name))
        if f.name in {"published_at", "updated_at", "revision_at", "first_observed_at"}:
            out[f.name] = utc(value)
            if value is not None and out[f.name] is None:
                raise InvalidNews("INVALID_TIMESTAMP")
        elif f.name in {"timestamp_trusted", "historical_version_available"}:
            out[f.name] = boolean(value)
        elif f.name == "claims":
            out[f.name] = tuple(normalize_claim(v) for v in sequence(value, MAX_CLAIMS))
        elif f.name == "url":
            out[f.name] = safe_url(value)
        elif f.name == "source_class":
            out[f.name] = choice(value, SOURCE_CLASSES)
        elif f.name == "raw_metadata":
            if not isinstance(value, dict):
                raise InvalidNews("INVALID_METADATA")
            out[f.name] = {k: text(value[k], limit=512) for k in
                          ("language", "license", "provider_record_id") if k in value}
        else:
            out[f.name] = text(value, required=f.name in
                {"item_id", "provider_id", "publisher", "title", "timestamp_basis"})
    item = NewsItem(**out)
    if item.provider_id != provider_id:
        raise InvalidNews("PROVIDER_ID_MISMATCH")
    if len({c.claim_id for c in item.claims}) != len(item.claims):
        raise InvalidNews("DUPLICATE_CLAIM_ID")
    digest = content_digest(item)
    if item.content_hash is not None and item.content_hash != digest:
        raise InvalidNews("CONTENT_HASH_MISMATCH")
    return replace(item, content_hash=digest)


def headline_key(title):
    return " ".join(re.findall(r"\w+", title.casefold()))
