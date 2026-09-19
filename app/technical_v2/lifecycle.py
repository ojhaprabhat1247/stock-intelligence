"""Event-sourced, deterministic setup lifecycle. Boundaries freeze at creation."""
from dataclasses import dataclass, field, asdict
from hashlib import sha256
import json


@dataclass
class SetupLifecycle:
    symbol: str
    interval: str = "1d"
    setup: dict | None = None
    transitions: list = field(default_factory=list)
    last_bar: str | None = None
    last_payload: str | None = None
    knowledge_at: str | None = None

    def snapshot(self):
        return json.loads(json.dumps(asdict(self)))

    @classmethod
    def restore(cls, snapshot):
        return cls(**json.loads(json.dumps(snapshot)))

    def step(self, bar, base, atr, participation):
        at = bar["at"]
        payload = json.dumps([bar,base,atr,participation],sort_keys=True,allow_nan=False)
        if at == self.last_bar:
            if payload != self.last_payload:
                raise ValueError("Revised bar requires causal replay from prior snapshot")
            return self.output()
        if self.last_bar is not None and at < self.last_bar:
            raise ValueError("Lifecycle bars must be chronological")
        self.last_bar, self.last_payload = at, payload
        self.knowledge_at = bar.get("available_at", at)
        if self.setup:
            self.setup["bars_elapsed"] += 1
            if self.setup["bars_elapsed"] > 60:
                self._transition("EXPIRED",at,{"reason":"60_COMPLETED_BARS"})
                self.setup = None
        if self.setup is None and base.get("state") in {"BASE_FORMING","BASE_MATURE","TIGHTENING"}:
            identity = f"{self.symbol}|{self.interval}|{base['start_at']}|{base.get('end_at',base['confirmed_at'])}|{base['high']:.12g}|{base['low']:.12g}"
            self.setup = dict(setup_id=sha256(identity.encode()).hexdigest()[:24],
                boundary_version=1, boundary=base["high"], support=base["low"],
                created_at=self.knowledge_at, originating_bar_at=at, origin=base.copy(), state="NO_SETUP", bars_elapsed=0,
                expires_after_bars=60, breakout_at=None, peak_close=bar["close"],
                invalidation=base["low"]-.25*atr)
            self._transition("BASE_FORMING",at,{"origin_confirmed_at":base["confirmed_at"]})
        if not self.setup:
            return self.output()
        s = self.setup
        if s["state"] in {"FAILED_BREAKOUT","BREAKDOWN"}:
            return self.output()
        level, support = s["boundary"],s["support"]
        close, low, high = bar["close"],bar["low"],bar["high"]
        tolerance = .25*atr
        evidence = dict(close=close, boundary=level, support=support, atr=atr,
            participation_reference="VOLUME_PARTICIPATION", rvol=participation.get("rvol"))
        state = s["state"]
        if close < support-tolerance:
            state = "BREAKDOWN"
        elif s["breakout_at"] is not None:
            if close < level-tolerance:
                state = "FAILED_BREAKOUT"
            elif close-level > 3*atr:
                state = "EXTENDED"
            elif low <= level+tolerance and close >= level and at > s["breakout_at"]:
                state = "RETEST"
            elif close > s["peak_close"]+tolerance:
                state = "CONTINUATION"
        elif close > level+tolerance and participation.get("rvol",0) >= 1.5 and participation.get("confidence",0) >= 75:
            s["breakout_at"] = at
            state = "EXTENDED" if close-level > 3*atr else "BREAKOUT_CONFIRMED"
        elif high >= level:
            state = "BREAKOUT_ATTEMPT"
        elif 0 <= level-close <= atr:
            state = "BREAKOUT_APPROACHING"
        else:
            state = "BASE_FORMING"
        s["peak_close"] = max(close,s["peak_close"])
        self._transition(state,at,evidence)
        return self.output()

    def _transition(self,state,at,evidence):
        if self.setup["state"] != state:
            self.transitions.append(dict(setup_id=self.setup["setup_id"],
                from_state=self.setup["state"], state=state, at=at,
                available_at=self.knowledge_at, evidence=evidence))
            self.setup["state"] = state

    def output(self):
        return dict(state=self.setup["state"] if self.setup else "NO_SETUP",
            setup=json.loads(json.dumps(self.setup)),
            transitions=json.loads(json.dumps(self.transitions)))
