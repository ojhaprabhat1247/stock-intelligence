"""Append-only snapshots; separate atomic evaluator artifacts and hashed caches."""
from dataclasses import asdict
import gzip
import importlib
import json
from pathlib import Path

from .models import ReplayContext, ReplayFailure, FailurePhase, ReplaySnapshot, canonical, digest, utc

# Fixed allowlist: a persisted kind tag never names arbitrary code.
BAR_ARCHIVE_KINDS = {"PLAIN": ("app.backtesting.archives", "BarArchive"),
                     "VINTAGED": ("app.historical_data.market_archive", "VintagedBarArchive")}


def bar_archive_payload(archive):
    """Serialized archive; non-plain kinds are tagged so reloads keep their as_of semantics."""
    value = asdict(archive)
    kind = getattr(type(archive), "ARCHIVE_KIND", "PLAIN")
    if kind != "PLAIN":
        value["archive_kind"] = kind
    return value


def bar_archive_from_payload(raw):
    """Untagged legacy payloads load as plain BarArchive."""
    raw = dict(raw)
    kind = raw.pop("archive_kind", "PLAIN")
    if kind not in BAR_ARCHIVE_KINDS:
        raise ValueError("Unknown bar archive kind")
    module, name = BAR_ARCHIVE_KINDS[kind]
    return getattr(importlib.import_module(module), name)(**raw)


class RunStorage:
    def __init__(self, root, run_id):
        import re
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", run_id):
            raise ValueError("Safe run_id required")
        self.directory = Path(root).resolve() / run_id

    def initialize(self, manifest, *, resume=False):
        self.directory.mkdir(parents=True, exist_ok=True)
        file = self.directory / "manifest.json"
        if file.exists():
            old = json.loads(file.read_text(encoding="utf-8"))
            if not resume:
                raise ValueError("Run already exists; explicitly request resume")
            if old["configuration_hash"] != manifest["configuration_hash"]:
                raise ValueError("Resume inputs, code, schedule, or policy changed")
            return old
        if any(self.directory.iterdir()):
            raise ValueError("Run directory contains unmanifested artifacts")
        self.write_json("manifest.json", manifest)
        return manifest

    def write_json(self, name, value):
        target = self.directory / name
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(canonical(value) + "\n", encoding="utf-8")
        temporary.replace(target)

    def write_jsonl(self, name, rows):
        target = self.directory / name
        temporary = target.with_suffix(target.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as out:
            for row in rows:
                out.write(canonical(row) + "\n")
        temporary.replace(target)

    def snapshots(self):
        file = self.directory / "replay_snapshots.jsonl"
        if not file.exists():
            return
        with file.open(encoding="utf-8") as source:
            for line in source:
                row = json.loads(line)
                yield ReplaySnapshot(row["snapshot_id"], canonical(row["payload"]))

    def append_snapshot(self, snapshot):
        # Snapshot JSON is immutable and checksummed; existing entries are never
        # overwritten by evaluator data. Runner handles idempotent event keys.
        with (self.directory / "replay_snapshots.jsonl").open("a", encoding="utf-8", newline="\n") as out:
            out.write(canonical({"snapshot_id": snapshot.snapshot_id, "payload": snapshot.payload()}) + "\n")
            out.flush()

    def cache_archive(self, archive):
        cache = self.directory / "bar_cache"
        cache.mkdir(exist_ok=True)
        target = cache / (archive.content_hash + ".json.gz")
        if target.exists():
            loaded = json.loads(gzip.decompress(target.read_bytes()))
            if digest(loaded) != archive.content_hash:
                raise ValueError("Corrupted immutable bar cache")
        else:
            target.write_bytes(gzip.compress(canonical(bar_archive_payload(archive)).encode("utf-8"), mtime=0))
        return target

    def write_context(self, context):
        # Exact causal inputs permit offline reproduction without huge raw
        # provider responses in every public snapshot.
        directory = self.directory / "contexts"
        directory.mkdir(exist_ok=True)
        data = canonical(context).encode("utf-8")
        target = directory / (digest(context) + ".json.gz")
        if not target.exists():
            target.write_bytes(gzip.compress(data, mtime=0))
        return target.name


def load_context(path):
    raw = json.loads(gzip.decompress(Path(path).read_bytes()))
    if Path(path).name != digest(raw) + ".json.gz":
        raise ValueError("Context checksum mismatch")
    raw["evaluation_time"] = utc(raw["evaluation_time"])
    raw["failures"] = tuple(ReplayFailure(f["symbol"], utc(f["evaluation_time"]), FailurePhase(f["phase"]),
        f["reason"], f["fatal"]) for f in raw["failures"])
    return ReplayContext(**raw)


def load_bar_archive(path):
    archive = bar_archive_from_payload(json.loads(gzip.decompress(Path(path).read_bytes())))
    if Path(path).name != archive.content_hash + ".json.gz":
        raise ValueError("Archive checksum mismatch")
    return archive
