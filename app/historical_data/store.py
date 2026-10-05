"""Append-only, checksummed JSONL archive store (single writer).

Layout: <root>/records/<record_type>/<partition>.jsonl, <root>/quarantine/
<record_type>.jsonl and <root>/manifests.jsonl. Each line is canonical JSON with
its record content hash; any edit, truncation or reordering is detected on read.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.parse import quote, unquote

from app.backtesting.models import canonical, digest
from .models import RECORD_CLASSES, RecordType, RecordValidationError


class ArchiveCorruptionError(ValueError):
    pass


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temporary, path)


def _lines(path):
    if not path.exists():
        return []
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        raise ArchiveCorruptionError(f"Truncated archive file: {path.name}")
    lines = data.split(b"\n")[:-1]
    result = []
    for number, raw in enumerate(lines, 1):
        try:
            text = raw.decode("utf-8")
            value = json.loads(text)
        except (UnicodeDecodeError, ValueError):
            raise ArchiveCorruptionError(f"Unreadable line {number} in {path.name}") from None
        if canonical(value) != text:
            raise ArchiveCorruptionError(f"Non-canonical line {number} in {path.name}")
        result.append(value)
    return result


class ArchiveStore:
    def __init__(self, root):
        self.root = Path(root)

    def _file(self, record_type, key):
        return self.root / "records" / RecordType(record_type).value / (quote(key, safe="") + ".jsonl")

    def keys(self, record_type):
        directory = self.root / "records" / RecordType(record_type).value
        return sorted(unquote(p.name[:-6]) for p in directory.glob("*.jsonl")) if directory.exists() else []

    def read(self, record_type, key=None):
        record_type = RecordType(record_type)
        cls = RECORD_CLASSES[record_type]
        records = []
        for name in ([key] if key is not None else self.keys(record_type)):
            path = self._file(record_type, name)
            for line in _lines(path):
                try:
                    record = cls.from_dict(line["record"])
                except (RecordValidationError, KeyError, TypeError):
                    raise ArchiveCorruptionError(f"Invalid record in {path.name}") from None
                if record.content_hash != line.get("content_hash") or record.partition_key != name:
                    raise ArchiveCorruptionError(f"Checksum mismatch in {path.name}")
                records.append(record)
        return records

    def append(self, records):
        """Append new records; existing bytes are verified and never rewritten."""
        grouped = {}
        for record in records:
            grouped.setdefault((record.RECORD_TYPE, record.partition_key), []).append(record)
        fingerprints = {}
        for (record_type, key), items in sorted(grouped.items(), key=lambda kv: (kv[0][0].value, kv[0][1])):
            path = self._file(record_type, key)
            existing = {r.content_hash for r in self.read(record_type, key)}
            old = path.read_bytes() if path.exists() else b""
            new = []
            for record in sorted(items, key=lambda r: (r.event_date(), r.content_hash)):
                if record.content_hash not in existing:
                    existing.add(record.content_hash)
                    new.append(canonical({"content_hash": record.content_hash, "record": record.to_dict()}))
            if new:
                atomic_write(path, old + "".join(line + "\n" for line in new).encode("utf-8"))
            fingerprints[self.relative(path)] = self.fingerprint(path)
        return fingerprints

    def relative(self, path):
        return path.relative_to(self.root).as_posix()

    def fingerprint(self, path):
        data = Path(path).read_bytes() if Path(path).exists() else b""
        return {"lines": data.count(b"\n"), "sha256": sha256(data).hexdigest()}

    def verify_fingerprints(self, fingerprints):
        """Earlier content must be byte-identical; later appends are permitted."""
        for relative, expected in fingerprints.items():
            path = self.root / relative
            data = path.read_bytes() if path.exists() else b""
            prefix = b"".join(line + b"\n" for line in data.split(b"\n")[:expected["lines"]])
            if data.count(b"\n") < expected["lines"] or sha256(prefix).hexdigest() != expected["sha256"]:
                raise ArchiveCorruptionError(f"Archive content changed since manifest: {relative}")
        return True

    def quarantine(self, record_type, rejected):
        if not rejected:
            return
        path = self.root / "quarantine" / (RecordType(record_type).value + ".jsonl")
        _lines(path)
        old = path.read_bytes() if path.exists() else b""
        rows = "".join(canonical({"reason": reason, "payload": payload}) + "\n" for reason, payload in rejected)
        atomic_write(path, old + rows.encode("utf-8"))

    def quarantined(self, record_type):
        return _lines(self.root / "quarantine" / (RecordType(record_type).value + ".jsonl"))

    def write_manifest(self, manifest):
        path = self.root / "manifests.jsonl"
        self.manifests()
        value = manifest.to_dict()
        line = canonical({"manifest_hash": digest(value), "manifest": value})
        old = path.read_bytes() if path.exists() else b""
        atomic_write(path, old + (line + "\n").encode("utf-8"))

    def manifests(self):
        from .manifests import ArchiveManifest
        result = []
        for line in _lines(self.root / "manifests.jsonl"):
            if digest(line.get("manifest")) != line.get("manifest_hash"):
                raise ArchiveCorruptionError("Manifest checksum mismatch")
            result.append(ArchiveManifest.from_dict(line["manifest"]))
        return result

    def verify(self):
        """Re-hash every record, quarantine row, manifest and manifest fingerprint."""
        counts = {t.value: len(self.read(t)) for t in RecordType}
        for t in RecordType:
            self.quarantined(t)
        for manifest in self.manifests():
            self.verify_fingerprints(json.loads(manifest.file_fingerprints_json))
        return counts
