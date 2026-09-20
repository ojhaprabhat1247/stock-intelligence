from dataclasses import replace
import pandas as pd

from app.data.market_clock import validate_daily_data_freshness
from app.technical_v2.bars import eligible_bars, timestamp
from app.technical_v2.context import relative_strength, absolute_context
from .models import RotationPolicy, RotationResult


def analyze_sector_rotation(sector_id, sector_data, market_data, contract, *, policy=None):
    policy = policy or RotationPolicy()
    empty = RotationResult(sector_id, "UNAVAILABLE", timestamp(contract.evaluation_time).isoformat(),
                           policy_version=policy.version)
    if contract.interval != "1d":
        return replace(empty, reason="DAILY_SECTOR_ROTATION_ONLY")
    if sector_data is None or market_data is None:
        return replace(empty, reason="BENCHMARK_UNAVAILABLE")
    try:
        sector = eligible_bars(sector_data, replace(contract,
            provider=sector_data.attrs.get("provider", contract.provider)))
        market = eligible_bars(market_data, replace(contract,
            provider=market_data.attrs.get("provider", contract.provider)))
        for data in (sector, market):
            validate_daily_data_freshness(data.index[-1], exchange=contract.exchange,
                                          current_time=contract.evaluation_time)
        if sector.index[-1].date() != market.index[-1].date():
            return replace(empty, reason="BENCHMARK_DATE_MISMATCH")
        rs = relative_strength(sector, market)
        periods = rs["periods"]
        if not periods:
            return replace(empty, reason="INSUFFICIENT_MATCHED_HISTORY")
        # Same aligned session endpoints as Technical V2; returns here merely
        # expose the two operands of its existing relative-return calculation.
        sector_close, market_close = sector.Close.copy(), market.Close.copy()
        sector_close.index = sector_close.index.normalize()
        market_close.index = market_close.index.normalize()
        pair = pd.concat([sector_close.rename("sector"), market_close.rename("market")],
                         axis=1, join="inner").dropna()
        for values in periods.values():
            old, current = pair.iloc[-1 - values["lookback"]], pair.iloc[-1]
            values["sector_return"] = float(100 * (current.sector / old.sector - 1))
            values["benchmark_return"] = float(100 * (current.market / old.market - 1))
        level = sum(p["relative_return"] for p in periods.values()) / len(periods)
        change = rs.get("rs_trend")
        if change is not None and change > policy.change_band:
            state = "LEADING" if level > policy.neutral_band else "IMPROVING"
        elif change is not None and change < -policy.change_band:
            state = "LAGGING" if level < -policy.neutral_band else "WEAKENING"
        else:
            state = "LEADING" if level > policy.neutral_band else "LAGGING" if level < -policy.neutral_band else "NEUTRAL"
        # Reporting score reuses the Discovery RS evidence transform. It is
        # context only and never added to a stock's own sector-relative vote.
        from app.discovery.evidence import rs_evidence
        from app.discovery.models import EvidenceFamily
        score = rs_evidence(rs, EvidenceFamily.SECTOR_RS)
        coverage = len(periods) / 3 * 100
        return replace(empty, state=state, periods=periods,
            available_at=max(sector.available_at.max(), market.available_at.max()).isoformat(),
            relative_strength_score=score.score, acceleration=rs["acceleration"], rs_trend=change,
            trend_direction=absolute_context(sector)["state"], coverage=coverage,
            confidence=coverage, data_quality="VALID" if coverage == 100 else "PARTIAL_HISTORY",
            availability_basis=sector.attrs["availability_basis"],
            benchmark_metadata={"sector_provider": sector_data.attrs.get("provider", contract.provider),
                "market_provider": market_data.attrs.get("provider", contract.provider),
                "matched_sessions": rs["matched_rows"],
                "sector_last_completed": sector.index[-1].isoformat(),
                "market_last_completed": market.index[-1].isoformat(),
                "market_availability_basis": market.attrs["availability_basis"]})
    except (ValueError, TypeError, KeyError, RuntimeError) as error:
        return replace(empty, reason=f"INVALID_BENCHMARK_DATA: {type(error).__name__}: {error}")
