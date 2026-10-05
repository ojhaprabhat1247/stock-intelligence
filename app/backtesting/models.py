"""Immutable replay contracts; outcome types live across an explicit boundary."""
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime, timezone
from enum import Enum
from hashlib import sha256
import json
from math import isfinite
import re


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Aware timestamp required")
    return value.astimezone(timezone.utc)


def plain(value):
    if is_dataclass(value):
        return plain(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    return value


def canonical(value):
    return json.dumps(plain(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


class UniverseMode(str, Enum):
    EXPLICIT_SYMBOL_LIST = "EXPLICIT_SYMBOL_LIST"
    VERIFIED_POINT_IN_TIME_UNIVERSE = "VERIFIED_POINT_IN_TIME_UNIVERSE"
    CURRENT_UNIVERSE_RESEARCH_ASSUMPTION = "CURRENT_UNIVERSE_RESEARCH_ASSUMPTION"


class FailurePhase(str, Enum):
    UNIVERSE = "UNIVERSE"
    MARKET_DATA = "MARKET_DATA"
    FUNDAMENTALS = "FUNDAMENTALS"
    TECHNICAL = "TECHNICAL"
    VALUATION = "VALUATION"
    FORECAST = "FORECAST"
    LABEL = "LABEL"
    EVALUATION = "EVALUATION"
    DECISION = "DECISION"
    DISCOVERY = "DISCOVERY"


@dataclass(frozen=True)
class ReplayFailure:
    symbol: str
    evaluation_time: datetime
    phase: FailurePhase
    reason: str
    fatal: bool = True


@dataclass(frozen=True)
class MembershipSnapshot:
    symbols: tuple[str, ...]
    membership_as_of: datetime
    available_at: datetime
    valid_until: datetime
    source: str
    version: str
    historical_verified: bool = False
    includes_delisted: bool = False

    def __post_init__(self):
        if isinstance(self.symbols, str) or any(not isinstance(s, str) or not s.strip() for s in self.symbols):
            raise ValueError("Explicit membership symbols required")
        object.__setattr__(self, "symbols", tuple(sorted({s.strip().upper() for s in self.symbols})))
        for name in ("membership_as_of", "available_at", "valid_until"):
            object.__setattr__(self, name, utc(getattr(self, name)))
        if (self.membership_as_of >= self.valid_until or not self.source or not self.version
                or type(self.historical_verified) is not bool or type(self.includes_delisted) is not bool):
            raise ValueError("Invalid historical membership contract")


@dataclass(frozen=True)
class ReplayRequest:
    run_id: str
    symbols: tuple[str, ...]
    evaluation_times: tuple[datetime, ...]
    universe_mode: UniverseMode = UniverseMode.EXPLICIT_SYMBOL_LIST
    universe_source: str = "RESEARCHER_EXPLICIT_SELECTION"
    membership: tuple[MembershipSnapshot, ...] = ()
    allow_current_universe_assumption: bool = False
    benchmark: str = "^NSEI"
    exchange: str = "NSE"
    interval: str = "1d"
    convention: str = "SESSION_DATE"
    capital: float = 100000.
    risk_percent: float = .5

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", self.run_id):
            raise ValueError("Safe run_id required")
        if isinstance(self.symbols, str) or any(not isinstance(s, str) or not s.strip() for s in self.symbols):
            raise ValueError("Explicit symbol sequence required")
        object.__setattr__(self, "symbols", tuple(sorted({s.strip().upper() for s in self.symbols})))
        object.__setattr__(self, "evaluation_times", tuple(sorted({utc(t) for t in self.evaluation_times})))
        object.__setattr__(self, "universe_mode", UniverseMode(self.universe_mode))
        object.__setattr__(self, "membership", tuple(self.membership))
        if not self.evaluation_times or not self.universe_source or not self.benchmark:
            raise ValueError("Schedule and named input sources required")
        if self.universe_mode != UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE and not self.symbols:
            raise ValueError("Explicit symbols required; current universe is never loaded implicitly")
        if self.universe_mode == UniverseMode.CURRENT_UNIVERSE_RESEARCH_ASSUMPTION and not self.allow_current_universe_assumption:
            raise ValueError("Current-universe research assumption requires explicit opt-in")
        if any(not isfinite(v) or v <= 0 for v in (self.capital, self.risk_percent)):
            raise ValueError("Finite positive sizing parameters required")
        from app.technical_v2.bars import BarContract
        BarContract(self.interval, self.evaluation_times[0], self.convention, "STRICT_REPLAY", self.exchange)


@dataclass(frozen=True)
class ReplayContext:
    """Only prefiltered features. JSON strings avoid mutable nested DataFrames."""
    run_id: str
    symbol: str
    evaluation_time: datetime
    stock_json: str
    market_json: str | None
    sector_json: str | None
    fundamentals_json: str | None
    provenance_json: str
    contract_json: str
    universe_json: str
    sector_classification_json: str
    capital: float
    risk_percent: float
    failures: tuple[ReplayFailure, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "evaluation_time", utc(self.evaluation_time))
        object.__setattr__(self, "failures", tuple(self.failures))


FORBIDDEN_FEATURE_KEYS = frozenset({"forward_return", "benchmark_forward_return", "excess_return",
    "realized_class", "outcomes", "future_prices", "labels", "mfe", "mae",
    "time_to_threshold", "api_key", "access_token", "refresh_token", "password", "secret"})


def assert_feature_only(value):
    if isinstance(value, dict):
        if FORBIDDEN_FEATURE_KEYS.intersection(str(k).lower() for k in value):
            raise ValueError("Outcome/secret fields forbidden in replay features")
        # Forecast V1 publishes this static evaluation-contract descriptor.
        # It contains no observed label and must remain byte-for-byte intact.
        if "outcome" in value and value["outcome"] != "SIMPLE_CLOSE_TO_CLOSE_RETURN":
            raise ValueError("Observed outcomes forbidden in replay features")
        for item in value.values():
            assert_feature_only(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            assert_feature_only(item)


@dataclass(frozen=True)
class ReplaySnapshot:
    snapshot_id: str
    payload_json: str

    def __post_init__(self):
        payload = json.loads(self.payload_json)
        assert_feature_only(payload)
        if digest(payload) != self.snapshot_id:
            raise ValueError("Snapshot checksum mismatch")
        for key in ("run_id", "symbol", "evaluation_time", "mode", "forecast", "discovery", "reference"):
            if key not in payload:
                raise ValueError("Incomplete replay snapshot")
        if payload["mode"] != "HISTORICAL_REPLAY":
            raise ValueError("Historical snapshot required")

    @classmethod
    def freeze(cls, payload):
        return cls(digest(payload), canonical(payload))

    def payload(self):
        """Return a copy; no caller can mutate the frozen prediction."""
        return json.loads(self.payload_json)


@dataclass(frozen=True)
class ReplayResult:
    snapshot: ReplaySnapshot | None
    failures: tuple[ReplayFailure, ...] = ()


@dataclass(frozen=True)
class ForwardOutcome:
    snapshot_id: str
    symbol: str
    evaluation_time: datetime
    horizon: str
    policy_version: str
    status: str = "UNAVAILABLE"
    reason: str | None = None
    sessions: int = 0
    end_at: datetime | None = None
    label_available_at: datetime | None = None
    forward_return: float | None = None
    benchmark_forward_return: float | None = None
    excess_return: float | None = None
    mfe: float | None = None
    mae: float | None = None
    max_drawdown: float | None = None
    realized_class: str | None = None
    hit: bool | None = None
    time_to_threshold: int | None = None
    threshold_at: datetime | None = None
    source_versions_json: str = "{}"


@dataclass(frozen=True)
class EvaluationRecord:
    snapshot_id: str
    symbol: str
    evaluation_time: datetime
    horizon: str
    payload_json: str

    def payload(self):
        return json.loads(self.payload_json)


@dataclass(frozen=True)
class MissedWinnerRecord:
    snapshot_id: str
    symbol: str
    horizon: str
    reason: str
    evidence_at_t_json: str
    outcome_json: str


@dataclass(frozen=True)
class FalsePositiveRecord:
    snapshot_id: str
    symbol: str
    horizon: str
    evidence_at_t_json: str
    outcome_json: str
    risk_gate_blocked_at_t: bool
    risk_gate_saved_system: str = "NOT_ESTABLISHED_NO_FILL_SIMULATION"
    entry_condition_ever_valid: str = "NOT_EVALUATED_NO_FILL_SIMULATION"


@dataclass(frozen=True)
class BacktestMetrics:
    payload_json: str

    def payload(self):
        return json.loads(self.payload_json)


@dataclass(frozen=True)
class BacktestRun:
    run_id: str
    directory: str
    snapshot_count: int
    label_count: int
    failure_count: int
    metrics: BacktestMetrics


@dataclass(frozen=True)
class EvaluationWindow:
    start: datetime
    end: datetime
    labels_end: datetime | None = None

    def __post_init__(self):
        object.__setattr__(self, "start", utc(self.start))
        object.__setattr__(self, "end", utc(self.end))
        if self.start > self.end:
            raise ValueError("Reversed evaluation window")
        if self.labels_end is not None:
            object.__setattr__(self, "labels_end", utc(self.labels_end))
            if self.labels_end < self.end:
                raise ValueError("Label maturity cannot precede final prediction")


@dataclass(frozen=True)
class TimeSplit:
    train: EvaluationWindow
    validation: EvaluationWindow
    test: EvaluationWindow

    def __post_init__(self):
        for earlier, later in ((self.train, self.validation), (self.validation, self.test)):
            if earlier.end >= later.start:
                raise ValueError("Chronological splits must not overlap")
            if earlier.labels_end is None or earlier.labels_end >= later.start:
                raise ValueError("Explicit label-maturity purge required between splits")


@dataclass(frozen=True)
class WalkForwardFold:
    index: int
    split: TimeSplit
    policy_frozen_at: datetime

    def __post_init__(self):
        if type(self.index) is not int or self.index < 0:
            raise ValueError("Nonnegative fold index required")
        object.__setattr__(self, "policy_frozen_at", utc(self.policy_frozen_at))
        if self.policy_frozen_at >= self.split.validation.start:
            raise ValueError("Policy must be frozen before validation")


def validate_folds(folds):
    for previous, current in zip(folds, folds[1:]):
        if (current.index <= previous.index or current.split.train.end <= previous.split.train.end
                or current.split.test.start <= previous.split.test.end
                or current.policy_frozen_at < previous.policy_frozen_at):
            raise ValueError("Walk-forward fold ordering violated")
    return tuple(folds)
