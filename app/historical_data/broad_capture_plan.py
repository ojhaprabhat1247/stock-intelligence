"""Frozen per-session plans for broad-universe verified daily capture.

The capture universe is the CURRENT operational NSE cash-equity universe from the existing
Angel Instrument Master eligibility policy (UniverseService / filter_instruments). It is a capture
work list, never survivorship-free historical membership evidence; replay membership still needs
verified Historical Membership V1 records.

Layout (operational metadata only, outside the immutable records/ tree):
<root>/capture_plans/<EXCHANGE>/<SESSION>/plans/<plan_hash>.json      write-once, checksummed
<root>/capture_plans/<EXCHANGE>/<SESSION>/activations.jsonl            append-only, checksummed lines
<root>/capture_plans/<EXCHANGE>/<SESSION>/checkpoints/<plan_hash>.json checksummed, atomically replaced
<root>/capture_plans/<EXCHANGE>/<SESSION>/runs/<plan_hash>/capture_runs/  DailyBarCapture receipts

The archive is the only truth for captured bars: coverage is always recomputed from archived
VERIFIED_POINT_IN_TIME forward-capture bars; a checkpoint only carries attempt bookkeeping.
"""
from dataclasses import asdict, dataclass, fields
from collections import Counter
import json
from pathlib import Path

from app.backtesting.models import canonical, digest, utc
from app.data.universe.models import UNIVERSE_POLICY_VERSION
from .daily_bar_capture import CAPTURE_SCHEMA_VERSION, VERIFICATION_BASIS
from .models import SYMBOL_PATTERN, RecordType, VerificationStatus
from .store import ArchiveCorruptionError, atomic_write

PLAN_SCHEMA_VERSION = "broad-capture-plan-v1.0"
CHECKPOINT_SCHEMA_VERSION = "broad-capture-checkpoint-v1.0"
CAPTURE_ELIGIBILITY_VERSION = "broad-capture-eligibility-v1.2"
CAPTURE_POLICY_VERSION = f"{CAPTURE_SCHEMA_VERSION}:{VERIFICATION_BASIS}"
UNIVERSE_LABELS = ("CURRENT_OPERATIONAL_CAPTURE_UNIVERSE", "NOT_SURVIVORSHIP_FREE_EVIDENCE")
UNIVERSE_SOURCE = "ANGEL_INSTRUMENT_MASTER"
# Angel One is the only production broad-capture provider; Yahoo stays a development/test provider.
BROAD_CAPTURE_PROVIDERS = frozenset({"ANGEL_ONE"})
SUPPORTED_EXCHANGES = frozenset({"NSE"})
MAX_BATCH_SIZE = 500
FULL_PLAN = "FULL_CURRENT_UNIVERSE"
LIMITED_PLAN = "LIMITED_TEST_PLAN"
CAPTURED_OUTCOMES = frozenset({"ARCHIVED", "DUPLICATE"})


class PlanCorruptionError(ArchiveCorruptionError):
    pass


class UniverseUnavailable(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def positive_int(value, name, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or (maximum and value > maximum):
        raise ValueError(f"{name} must be an integer between 1 and {maximum}" if maximum
                         else f"{name} must be a positive integer")
    return value


# ---- universe -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CaptureUniverse:
    """Eligible current instruments, sorted by symbol: ((symbol, trading_symbol, token), ...)."""
    source: str
    policy_version: str
    snapshot_version: str
    retrieved_at: str | None
    instruments: tuple
    excluded: dict
    labels: tuple = UNIVERSE_LABELS

    @property
    def symbols(self):
        return tuple(item[0] for item in self.instruments)

    @property
    def universe_hash(self):
        return digest({"labels": list(self.labels), "source": self.source, "policy": self.policy_version,
                       "instruments": [list(item) for item in self.instruments]})


def capture_universe(snapshot):
    """Apply the archive symbol contract on top of the production universe eligibility result.

    ``snapshot`` is a UniverseService.load(mode="LIVE") result: NSE EQ series only, derivatives,
    indices, ETFs/funds, malformed and conflicting identities already rejected with counted reasons.
    Instruments the archive cannot key safely are excluded and counted, never guessed or repaired.
    """
    if getattr(snapshot, "status", None) != "AVAILABLE" or not snapshot.instruments:
        warnings = [w for w in getattr(snapshot, "warnings", ()) if w.startswith("UNIVERSE_PROVIDER_FAILURE")]
        raise UniverseUnavailable("UNIVERSE_UNAVAILABLE" + (":" + warnings[0].split(": ", 1)[-1] if warnings else ""))
    if snapshot.point_in_time_status != "CURRENT_ONLY_NOT_SURVIVORSHIP_FREE":
        raise UniverseUnavailable("UNIVERSE_NOT_CURRENT_OPERATIONAL")
    excluded = dict(snapshot.rejected_reasons)
    candidates = set()
    for item in snapshot.instruments:
        symbol = item.symbol.strip().upper()
        reason = None
        # NSE documents the NSETEST suffix as the marker for its internal dummy
        # securities. Keep this in broad capture so the shared fixed-list path
        # and general universe selection policy are unaffected.
        if item.exchange.strip().upper() == "NSE" and symbol.endswith("NSETEST"):
            reason = "TEST_INSTRUMENT"
        elif symbol.startswith("^") or not SYMBOL_PATTERN.fullmatch(symbol):
            reason = "CAPTURE_SYMBOL_PATTERN_UNSUPPORTED"
        elif (item.exchange != "NSE" or (item.series or "").upper() != "EQ" or item.metadata.get("expiry")
              or not item.token or item.trading_symbol.upper() != symbol + "-EQ"):
            reason = "CAPTURE_NOT_NSE_CASH_EQUITY"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        candidates.add((symbol, item.trading_symbol.upper(), str(item.token).strip()))
    # An identity must be unique on both symbol and token; every candidate in a collision is excluded,
    # so no winner is chosen and the result is independent of input order.
    symbol_counts = Counter(c[0] for c in candidates)
    token_counts = Counter(c[2] for c in candidates)
    chosen = {}
    for candidate in sorted(candidates):
        if symbol_counts[candidate[0]] > 1:
            reason = "CAPTURE_AMBIGUOUS_SYMBOL"
        elif token_counts[candidate[2]] > 1:
            reason = "CAPTURE_AMBIGUOUS_TOKEN"
        else:
            chosen[candidate[0]] = candidate
            continue
        excluded[reason] = excluded.get(reason, 0) + 1
    if not chosen:
        raise UniverseUnavailable("UNIVERSE_EMPTY_AFTER_CAPTURE_ELIGIBILITY")
    retrieved = snapshot.available_at.isoformat() if snapshot.available_at is not None else None
    return CaptureUniverse(snapshot.source, f"{UNIVERSE_POLICY_VERSION}+{CAPTURE_ELIGIBILITY_VERSION}",
                           snapshot.version, retrieved, tuple(chosen[s] for s in sorted(chosen)),
                           dict(sorted(excluded.items())))


# ---- plan -----------------------------------------------------------------------------------------------------

REQUEST_FIELDS = ("plan_schema_version", "exchange", "session_date", "provider", "universe_source",
                  "universe_policy_version", "benchmarks", "batch_size", "plan_kind", "limit",
                  "capture_policy_version", "settlement_minutes")
UNIVERSE_FIELDS = ("universe_hash", "universe_labels", "eligible_count", "symbols", "symbols_hash", "batches",
                   "batch_count", "session_close", "capture_window_closes_at", "excluded_counts")
INFO_FIELDS = ("universe_snapshot_version", "universe_retrieved_at", "created_at")


@dataclass(frozen=True)
class BroadCapturePlan:
    plan_schema_version: str
    exchange: str
    session_date: str
    provider: str
    universe_source: str
    universe_policy_version: str
    benchmarks: tuple
    batch_size: int
    plan_kind: str
    limit: int | None
    capture_policy_version: str
    settlement_minutes: float
    universe_hash: str
    universe_labels: tuple
    eligible_count: int
    symbols: tuple
    symbols_hash: str
    batches: tuple
    batch_count: int
    session_close: str
    capture_window_closes_at: str
    excluded_counts: dict
    universe_snapshot_version: str
    universe_retrieved_at: str | None
    created_at: str
    plan_hash: str

    def identity(self):
        return {name: getattr(self, name) for name in REQUEST_FIELDS + UNIVERSE_FIELDS}

    def request_key(self):
        return request_key({name: getattr(self, name) for name in REQUEST_FIELDS})

    def to_dict(self):
        return json.loads(canonical(asdict(self)))

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict) or set(raw) != {f.name for f in fields(cls)}:
            raise PlanCorruptionError("Plan manifest fields invalid")
        values = dict(raw)
        for name in ("benchmarks", "universe_labels", "symbols"):
            values[name] = tuple(values[name])
        values["batches"] = tuple(tuple(batch) for batch in values["batches"])
        plan = cls(**values)
        plan.validate()
        return plan

    def validate(self):
        """Every derived field must be reproducible from the plan's own inputs."""
        try:
            positive_int(self.batch_size, "batch_size", MAX_BATCH_SIZE)
            ok = (self.plan_schema_version == PLAN_SCHEMA_VERSION
                  and list(self.symbols) == sorted(set(self.symbols)) and len(self.symbols) >= 1
                  and self.batches == split_batches(self.symbols, self.batch_size)
                  and self.batch_count == len(self.batches)
                  and self.symbols_hash == digest(list(self.symbols))
                  and self.universe_labels == UNIVERSE_LABELS
                  and not set(self.symbols) & set(self.benchmarks)
                  and all(b.startswith("^") for b in self.benchmarks)
                  and (self.plan_kind, self.limit is None) in {(FULL_PLAN, True), (LIMITED_PLAN, False)}
                  and len(self.symbols) == (self.eligible_count if self.limit is None
                                            else min(self.limit, self.eligible_count))
                  and self.plan_hash == digest(self.identity()))
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise PlanCorruptionError("Plan manifest is internally inconsistent")
        return self


def request_key(values):
    return digest({name: values[name] for name in REQUEST_FIELDS})


def split_batches(symbols, batch_size):
    positive_int(batch_size, "batch_size", MAX_BATCH_SIZE)
    symbols = tuple(symbols)
    return tuple(symbols[i:i + batch_size] for i in range(0, len(symbols), batch_size))


def plan_request(*, exchange, session_date, provider, benchmarks, batch_size, limit, settlement_minutes):
    exchange, provider = exchange.strip().upper(), provider.strip().upper()
    if exchange not in SUPPORTED_EXCHANGES:
        raise ValueError("broad capture supports exchange NSE only")
    if provider not in BROAD_CAPTURE_PROVIDERS:
        raise ValueError("broad capture production provider must be ANGEL_ONE")
    benchmarks = tuple(sorted({b.strip().upper() for b in benchmarks if b.strip()}))
    if any(not b.startswith("^") or not SYMBOL_PATTERN.fullmatch(b) for b in benchmarks):
        raise ValueError("benchmarks must be explicit index tickers such as ^NSEI")
    positive_int(batch_size, "batch_size", MAX_BATCH_SIZE)
    if limit is not None:
        positive_int(limit, "limit")
    return {"plan_schema_version": PLAN_SCHEMA_VERSION, "exchange": exchange, "session_date": str(session_date),
            "provider": provider, "universe_source": UNIVERSE_SOURCE,
            "universe_policy_version": f"{UNIVERSE_POLICY_VERSION}+{CAPTURE_ELIGIBILITY_VERSION}",
            "benchmarks": benchmarks, "batch_size": batch_size, "plan_kind": FULL_PLAN if limit is None else LIMITED_PLAN,
            "limit": limit, "capture_policy_version": CAPTURE_POLICY_VERSION,
            "settlement_minutes": float(settlement_minutes)}


def build_plan(request, universe, *, session_close, capture_window_closes_at, created_at):
    if universe.source != request["universe_source"] or universe.policy_version != request["universe_policy_version"]:
        raise ValueError("universe does not match the requested source/policy")
    eligible = universe.symbols
    symbols = eligible if request["limit"] is None else eligible[:request["limit"]]
    batches = split_batches(symbols, request["batch_size"])
    values = dict(request, universe_hash=universe.universe_hash, universe_labels=universe.labels,
                  eligible_count=len(eligible), symbols=tuple(symbols), symbols_hash=digest(list(symbols)),
                  batches=batches, batch_count=len(batches), session_close=utc(session_close).isoformat(),
                  capture_window_closes_at=utc(capture_window_closes_at).isoformat(),
                  excluded_counts=dict(universe.excluded))
    identity = json.loads(canonical({name: values[name] for name in REQUEST_FIELDS + UNIVERSE_FIELDS}))
    return BroadCapturePlan(**values, universe_snapshot_version=universe.snapshot_version,
                            universe_retrieved_at=universe.retrieved_at, created_at=utc(created_at).isoformat(),
                            plan_hash=digest(identity)).validate()


# ---- persistence ----------------------------------------------------------------------------------------------

def _sealed(kind, value):
    return (canonical({"checksum": digest(value), kind: value}) + "\n").encode("utf-8")


def _unseal(path, kind):
    try:
        text = Path(path).read_bytes().decode("utf-8")
        line = json.loads(text)
    except (OSError, UnicodeDecodeError, ValueError):
        raise PlanCorruptionError(f"Unreadable {kind}: {Path(path).name}") from None
    if (not isinstance(line, dict) or set(line) != {"checksum", kind} or text != canonical(line) + "\n"
            or digest(line[kind]) != line["checksum"]):
        raise PlanCorruptionError(f"{kind} checksum mismatch: {Path(path).name}")
    return line[kind]


def plans_root(root, exchange):
    return Path(root) / "capture_plans" / exchange.strip().upper()


class SessionPlanStore:
    def __init__(self, root, exchange, session_date):
        self.root = Path(root)
        self.exchange = exchange.strip().upper()
        self.session_date = str(session_date)
        self.directory = plans_root(root, exchange) / self.session_date

    def plan_path(self, plan_hash):
        return self.directory / "plans" / f"{plan_hash}.json"

    def checkpoint_path(self, plan_hash):
        return self.directory / "checkpoints" / f"{plan_hash}.json"

    def receipt_root(self, plan_hash):
        return self.directory / "runs" / plan_hash

    @property
    def activations_path(self):
        return self.directory / "activations.jsonl"

    def exists(self):
        return self.activations_path.exists() or (self.directory / "plans").exists()

    def load_plan(self, plan_hash):
        path = self.plan_path(plan_hash)
        if not path.exists():
            raise PlanCorruptionError("Activated plan manifest missing")
        plan = BroadCapturePlan.from_dict(_unseal(path, "plan"))
        if plan.plan_hash != plan_hash or (plan.exchange, plan.session_date) != (self.exchange, self.session_date):
            raise PlanCorruptionError("Plan manifest does not match its location")
        return plan

    def activations(self):
        path = self.activations_path
        if not path.exists():
            return []
        data = path.read_bytes()
        if not data.endswith(b"\n"):
            raise PlanCorruptionError("Truncated plan activation log")
        result = []
        for number, raw in enumerate(data.split(b"\n")[:-1], 1):
            try:
                text = raw.decode("utf-8")
                line = json.loads(text)
            except (UnicodeDecodeError, ValueError):
                raise PlanCorruptionError(f"Unreadable activation line {number}") from None
            if (not isinstance(line, dict) or set(line) != {"checksum", "activation"} or text != canonical(line)
                    or digest(line["activation"]) != line["checksum"]
                    or line["activation"].get("revision") != number):
                raise PlanCorruptionError(f"Activation line {number} checksum/order mismatch")
            result.append(line["activation"])
        return result

    def active(self):
        """(active_plan or None, activations); every referenced plan must verify."""
        activations = self.activations()
        plans = {a["plan_hash"]: self.load_plan(a["plan_hash"]) for a in activations}
        if (self.directory / "plans").exists() and not activations:
            raise PlanCorruptionError("Plan manifests present without an activation log")
        return (plans[activations[-1]["plan_hash"]] if activations else None), activations

    def activate(self, plan, *, at, reason):
        path = self.plan_path(plan.plan_hash)
        if path.exists():
            if self.load_plan(plan.plan_hash).identity() != plan.identity():
                raise PlanCorruptionError("Existing plan manifest differs for the same plan hash")
        else:
            atomic_write(path, _sealed("plan", plan.to_dict()))
        activations = self.activations()
        entry = {"revision": len(activations) + 1, "plan_hash": plan.plan_hash, "activated_at": utc(at).isoformat(),
                 "reason": reason, "superseded_plan_hash": activations[-1]["plan_hash"] if activations else None}
        old = self.activations_path.read_bytes() if self.activations_path.exists() else b""
        atomic_write(self.activations_path, old + (canonical({"checksum": digest(entry), "activation": entry})
                                                   + "\n").encode("utf-8"))
        return entry

    def load_checkpoint(self, plan_hash):
        path = self.checkpoint_path(plan_hash)
        if not path.exists():
            return None
        value = _unseal(path, "checkpoint")
        if (not isinstance(value, dict) or value.get("plan_hash") != plan_hash
                or value.get("schema_version") != CHECKPOINT_SCHEMA_VERSION
                or not isinstance(value.get("symbols"), dict) or not isinstance(value.get("invocations"), list)
                or not isinstance(value.get("completed_batches"), list)):
            raise PlanCorruptionError("Checkpoint does not match its plan")
        return value

    def save_checkpoint(self, checkpoint):
        atomic_write(self.checkpoint_path(checkpoint["plan_hash"]), _sealed("checkpoint", checkpoint))


def new_checkpoint(plan):
    return {"schema_version": CHECKPOINT_SCHEMA_VERSION, "plan_hash": plan.plan_hash, "symbols": {},
            "completed_batches": [], "invocations": [], "updated_at": None}


def list_sessions(root, exchange):
    directory = plans_root(root, exchange)
    return sorted(p.name for p in directory.iterdir() if p.is_dir()) if directory.exists() else []


# ---- coverage (archive truth) ---------------------------------------------------------------------------------

def is_forward_capture(record):
    return (record.verification_status == VerificationStatus.VERIFIED_POINT_IN_TIME
            and record.provenance.get("verification_basis") == VERIFICATION_BASIS)


def archived_symbols(store, symbols, session_date, provider):
    """Symbols with a verified forward-capture bar for this session from the plan provider."""
    keys = set(store.keys(RecordType.BAR))
    result = set()
    for symbol in symbols:
        if symbol in keys and any(is_forward_capture(r) and r.source == provider and r.event_date() == session_date
                                  for r in store.read(RecordType.BAR, symbol)):
            result.add(symbol)
    return result


def coverage(store, plan, checkpoint):
    """Coverage from archived bars; the checkpoint only explains symbols that are still missing."""
    checkpoint = checkpoint or new_checkpoint(plan)
    captured = archived_symbols(store, plan.symbols + plan.benchmarks, plan.session_date, plan.provider)
    entries = checkpoint["symbols"]
    missing = [s for s in plan.symbols if s not in captured]
    counts = {"UNAVAILABLE": 0, "REJECTED": 0, "CONFLICT": 0, "NOT_ATTEMPTED": 0}
    reasons = {}
    for symbol in missing:
        entry = entries.get(symbol)
        outcome = entry["last_outcome"] if entry else "NOT_ATTEMPTED"
        if outcome in CAPTURED_OUTCOMES:
            outcome = "NOT_ATTEMPTED"
        counts[outcome] = counts.get(outcome, 0) + 1
        if entry:
            reasons[entry["last_reason"]] = reasons.get(entry["last_reason"], 0) + 1
    completed = [i for i, batch in enumerate(plan.batches) if all(s in captured for s in batch)]
    inconsistencies = sorted(
        [f"CHECKPOINT_CLAIMS_CAPTURE_NOT_IN_ARCHIVE:{s}" for s in missing
         if entries.get(s, {}).get("last_outcome") in CAPTURED_OUTCOMES]
        + [f"CHECKPOINT_BATCH_NOT_COMPLETE_IN_ARCHIVE:{i}" for i in checkpoint["completed_batches"]
           if i not in completed])
    benchmarks = {b: ("CAPTURED" if b in captured else
                      f"MISSING:{entries[b]['last_reason']}" if b in entries else "MISSING:NOT_ATTEMPTED")
                  for b in plan.benchmarks}
    stocks = len(plan.symbols) - len(missing)
    attempts = [e for s, e in entries.items() if s in set(plan.symbols) | set(plan.benchmarks)]
    complete = not missing and all(v == "CAPTURED" for v in benchmarks.values())
    return {"plan_hash": plan.plan_hash, "plan_kind": plan.plan_kind, "provider": plan.provider,
            "session_date": plan.session_date, "universe_size": plan.eligible_count,
            "requested_symbols": len(plan.symbols), "verified_archived": stocks,
            "duplicate": sum(1 for s in plan.symbols if s in captured
                             and entries.get(s, {}).get("last_outcome") == "DUPLICATE"),
            "unavailable": counts["UNAVAILABLE"], "rejected": counts["REJECTED"], "conflict": counts["CONFLICT"],
            "not_attempted": counts["NOT_ATTEMPTED"], "missing_count": len(missing),
            "coverage_percent": round(100.0 * stocks / len(plan.symbols), 4),
            "completed_batches": len(completed), "total_batches": plan.batch_count,
            "benchmarks": benchmarks, "missing_reasons": dict(sorted(reasons.items())),
            "first_attempt_at": min((e["first_attempt_at"] for e in attempts), default=None),
            "last_attempt_at": max((e["last_attempt_at"] for e in attempts), default=None),
            "capture_window_deadline": plan.capture_window_closes_at,
            "complete": complete, "broad_universe_complete": complete and plan.plan_kind == FULL_PLAN,
            "checkpoint_inconsistencies": inconsistencies, "basis": "ARCHIVE_VERIFIED_FORWARD_CAPTURE_BARS",
            "universe_labels": list(plan.universe_labels)}, missing, completed


def write_missing(path, symbols):
    """Deterministic (plan order), atomically replaced; safe to rerun."""
    atomic_write(Path(path), "".join(s + "\n" for s in symbols).encode("utf-8"))
    return str(path)
