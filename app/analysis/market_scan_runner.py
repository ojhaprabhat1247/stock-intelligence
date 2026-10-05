from datetime import datetime

from app.data.scan_data_builder import (
    build_multi_stock_scan_inputs,
)

from app.analysis.multi_stock_scanner import (
    scan_multiple_stocks,
)

from app.analysis.next_session_plan import (
    build_next_session_plans,
)

from app.analysis.fundamental_evidence import (
    apply_fundamental_overlay,
    build_fundamental_evidence,
)

from app.fundamentals.fundamental_service import (
    FundamentalService,
    FundamentalServiceResult,
)

from app.analysis.decision_engine import (
    DECISION_MODEL_VERSION,
    apply_decision_engine,
)

from app.analysis.unified_catalyst import UnifiedCatalystService
from app.discovery.integration import apply_discovery_v1
from app.valuation.integration import apply_valuation
from app.forecasting.integration import apply_forecast_to_records



def _apply_fundamentals(
    scan_result: dict,
    fundamental_service,
    catalyst_service=None,
    catalyst_as_of=None,
    evaluation_mode=None,
    valuation_prices=None,
) -> dict:

    qualified = []
    watchlist = []
    rejected = []

    records = (
        list(
            scan_result.get(
                "qualified",
                [],
            )
        )
        + list(
            scan_result.get(
                "watchlist",
                [],
            )
        )
        + list(
            scan_result.get(
                "rejected",
                [],
            )
        )
    )

    for record in records:

        if not isinstance(
            record,
            dict,
        ):
            continue

        symbol = (
            str(
                record.get(
                    "symbol",
                    "",
                )
            )
            .strip()
            .upper()
        )

        if not symbol:
            continue

        # FundamentalService currently exposes latest-state history only.  A
        # historical evaluation must never call it and accidentally feed future
        # information into either the legacy overlay or Discovery V1.
        if evaluation_mode == "HISTORICAL_REPLAY":
            service_result = FundamentalServiceResult(
                symbol=symbol,
                status="UNAVAILABLE",
                error="HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE",
            )
        else:
            try:
                service_result = fundamental_service.get(symbol)
            except Exception as error:
                service_result = FundamentalServiceResult(
                    symbol=symbol, status="UNAVAILABLE", error=type(error).__name__)

        evidence = (
            build_fundamental_evidence(
                service_result
            )
        )

        enriched = (
            apply_fundamental_overlay(
                scan_record=record,
                evidence=evidence,
            )
        )

        enriched = apply_valuation(enriched, service_result, evaluation_time=catalyst_as_of,
            mode=evaluation_mode or "LIVE", price_context=(valuation_prices or {}).get(symbol))

        # This is a short-lived in-memory adapter input.  Discovery removes it
        # before the final scan result is returned, so raw analysis objects are
        # not added to the public record contract.
        if evaluation_mode != "HISTORICAL_REPLAY":
            enriched["_forecast_v1_history"] = (getattr(service_result, "history", None)
                if getattr(service_result, "status", None) == "AVAILABLE" else None)
            enriched["_discovery_v1_fundamental_analysis"] = getattr(
                service_result,
                "analysis",
                None,
            )

        fundamental_history = getattr(
            service_result,
            "history",
            None,
        )

        catalyst_options = ({"mode": evaluation_mode, "evaluation_time": catalyst_as_of}
                            if evaluation_mode is not None else {"as_of": catalyst_as_of})
        catalyst_result = (catalyst_service or UnifiedCatalystService()).analyze(
            symbol, fundamental_history, **catalyst_options)

        enriched[
            "catalyst_evidence"
        ] = (
            catalyst_result
            .as_decision_evidence()
        )

        enriched[
            "catalyst_analysis"
        ] = {
            "available": (
                catalyst_result.available
            ),
            "score": (
                catalyst_result.score
            ),
            "state": (
                catalyst_result.state
            ),
            "confidence": (
                catalyst_result.confidence
            ),
            "reasons": (
                catalyst_result.reasons
            ),
            "metadata": (
                catalyst_result.metadata
            ),
        }

        decision = (
            str(
                enriched.get(
                    "decision",
                    "",
                )
            )
            .strip()
            .upper()
        )

        

        if decision == "QUALIFIED":

            qualified.append(
                enriched
            )

        elif decision == "WATCHLIST":

            watchlist.append(
                enriched
            )

        else:

            rejected.append(
                enriched
            )

    return {
        **scan_result,

        "qualified": qualified,

        "watchlist": watchlist,

        "rejected": rejected,

        "qualified_count": len(
            qualified
        ),

        "watchlist_count": len(
            watchlist
        ),

        "rejected_count": len(
            rejected
        ),

        "analyzed_count": (
            len(
                qualified
            )
            + len(
                watchlist
            )
            + len(
                rejected
            )
        ),
    }

def _apply_decision_engine(
    scan_result: dict,
) -> dict:

    qualified = []
    watchlist = []
    rejected = []

    for bucket_name, destination in (
        ("qualified", qualified),
        ("watchlist", watchlist),
        ("rejected", rejected),
    ):
        records = scan_result.get(
            bucket_name,
            [],
        )

        for record in records:

            if not isinstance(
                record,
                dict,
            ):
                continue

            destination.append(
                apply_decision_engine(
                record,
                catalyst_evidence=record.get(
                    "catalyst_evidence"
                ),
                news_evidence=record.get(
                    "news_evidence"
                ),
                valuation_evidence=record.get(
                    "valuation_evidence"
                ),
            )
        )

    return {
        **scan_result,

        "qualified": qualified,
        "watchlist": watchlist,
        "rejected": rejected,

        "decision_engine_enabled": True,

        "decision_model_version": (
            DECISION_MODEL_VERSION
        ),
    }


def run_market_scan(
    symbols: list[str],
    capital: float,
    risk_percent: float,
    period: str = "1y",
    interval: str = "1d",
    current_time: datetime | None = None,
    provider: str = "YAHOO",
    providers: list[str] | None = None,

    # Keep False for backward compatibility
    # until all company financial schemas
    # (bank/NBFC/insurance) are supported.
    use_fundamentals: bool = False,

    fundamental_service=None,
    use_announcements: bool = False,
    catalyst_service=None,
    deep_attachments: bool = False,
    news_service=None,
    evaluation_mode: str | None = None,
    news_time_boundary=None,
    technical_version: str = "V2",
    technical_state_store: dict | None = None,
    scan_context=None,
) -> dict:

    if technical_version not in {"V2", "LEGACY"}:
        raise ValueError("Unsupported technical version")

    if evaluation_mode not in (None, "LIVE", "HISTORICAL_REPLAY"):
        raise ValueError("Unsupported evaluation mode")
    if evaluation_mode == "HISTORICAL_REPLAY" and current_time is None:
        raise ValueError("Historical replay requires current_time")
    # Preserve legacy Catalyst clock semantics for existing callers. New News
    # callers must explicitly choose their mode when supplying a clock.
    if news_service is not None and current_time is not None and evaluation_mode is None:
        raise ValueError("News with current_time requires explicit evaluation_mode")

    if deep_attachments and (not isinstance(symbols, list) or len(symbols) != 1):
        raise ValueError("Deep attachments require an explicit single-stock scan.")

    if not isinstance(
        symbols,
        list,
    ):
        raise ValueError(
            "Symbols must be a list."
        )

    try:
        capital = float(
            capital
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise ValueError(
            "Capital must be numeric."
        ) from error

    try:
        risk_percent = float(
            risk_percent
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise ValueError(
            "Risk percent must be numeric."
        ) from error

    if capital <= 0:
        raise ValueError(
            "Capital must be greater "
            "than zero."
        )

    if risk_percent <= 0:
        raise ValueError(
            "Risk percent must be "
            "greater than zero."
        )

    # =================================================
    # 1. Build Data Layer Inputs
    # =================================================

    build_result = (
        build_multi_stock_scan_inputs(
            symbols=symbols,
            period=period,
            interval=interval,
            current_time=current_time,
            provider=provider,
            providers=providers,
            technical_version=technical_version,
            **({"scan_context": scan_context} if scan_context is not None else {}),
        )
    )

    ready_items = (
        build_result.get(
            "ready",
            [],
        )
    )

    builder_blocked = (
        build_result.get(
            "blocked",
            [],
        )
    )

    # =================================================
    # 2. Nothing Ready
    # =================================================

    if not ready_items:

        return {
            "execution_buckets": {"ready":[],"wait":[],"avoid":[],"no_setup":[],
                "blocked":[{**r,"decision_state":"BLOCK","execution_status":"BLOCK"} for r in builder_blocked]},
            "discovery_candidates": [],
            "discovery_v1_candidates": [],
            "qualified": [],
            "watchlist": [],
            "rejected": [],

            "blocked": (
                builder_blocked
            ),

            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": 0,

            "blocked_count": len(
                builder_blocked
            ),

            "analyzed_count": 0,

            "total_count": len(
                symbols
            ),

            "builder_ready_count": (
                build_result.get(
                    "ready_count",
                    0,
                )
            ),

            "builder_blocked_count": (
                build_result.get(
                    "blocked_count",
                    len(
                        builder_blocked
                    ),
                )
            ),

            "next_session": {
                "ready": [],
                "watch": [],
                "avoid": [],
                "no_setup": [],
                "blocked": [],
                "ready_count": 0,
                "watch_count": 0,
                "avoid_count": 0,
                "no_setup_count": 0,
                "blocked_count": 0,
            },
        }

    # =================================================
    # 3. Prepare Per-Stock Inputs
    # =================================================

    stocks = []

    for item in ready_items:

        if not isinstance(
            item,
            dict,
        ):
            continue

        if technical_state_store is not None and item.get("technical_options"):
            item = {**item, "technical_options":{**item["technical_options"],
                "checkpoint":technical_state_store.get(item.get("symbol"))}}

        stock_record = {
            **({"technical_options":item["technical_options"]} if item.get("technical_options") else {}),
            "symbol": (
                item.get(
                    "symbol"
                )
            ),

            "stock_data": (
                item.get(
                    "stock_data"
                )
            ),

            "market_data": (
                item.get(
                    "market_data"
                )
            ),

            "sector_data": (
                item.get(
                    "sector_data"
                )
            ),

            "market_session": (
                item.get(
                    "market_session",
                    "CLOSED",
                )
            ),

            "live_price": (
                item.get(
                    "live_price"
                )
            ),

            "stock_provider": (
                item.get(
                    "stock_provider"
                )
            ),

            "market_provider": (
                item.get(
                    "market_provider"
                )
            ),

            "sector_provider": (
                item.get(
                    "sector_provider"
                )
            ),

            "live_price_provider": (
                item.get(
                    "live_price_provider"
                )
            ),

            "stock_latest_timestamp": (
                item.get(
                    "stock_latest_timestamp"
                )
            ),

            "market_latest_timestamp": (
                item.get(
                    "market_latest_timestamp"
                )
            ),

            "sector_latest_timestamp": (
                item.get(
                    "sector_latest_timestamp"
                )
            ),

            "stock_fetched_at": (
                item.get(
                    "stock_fetched_at"
                )
            ),

            "market_fetched_at": (
                item.get(
                    "market_fetched_at"
                )
            ),

            "sector_fetched_at": (
                item.get(
                    "sector_fetched_at"
                )
            ),

            "live_price_fetched_at": (
                item.get(
                    "live_price_fetched_at"
                )
            ),
        }

        stocks.append(
            stock_record
        )

    # =================================================
    # 4. Technical Scanner
    # =================================================

    scan_result = (
        scan_multiple_stocks(
            stocks=stocks,
            capital=capital,
            risk_percent=risk_percent,
        )
    )

    # =================================================
    # 5. Fundamental Validation Layer
    # =================================================

    if catalyst_service is None:
        if use_announcements:
            from app.catalysts.providers.nse_announcements import NSEAnnouncementProvider
            from app.catalysts.providers.nse_transport import NSEAnnouncementTransport
            from app.catalysts.announcement_service import AnnouncementService
            from app.catalysts.attachment_enrichment import AttachmentEnrichmentService
            catalyst_service = UnifiedCatalystService(
                NSEAnnouncementProvider(transport=NSEAnnouncementTransport()),
                AnnouncementService(enrichment_service=AttachmentEnrichmentService(),
                                    enable_attachment_enrichment=deep_attachments))
        else:
            catalyst_service = UnifiedCatalystService()

    if use_fundamentals:

        if fundamental_service is None:

            fundamental_service = (
                FundamentalService()
            )

        scan_result = (
            _apply_fundamentals(
                scan_result=scan_result,
                fundamental_service=(
                    fundamental_service
                ),
                catalyst_service=catalyst_service,
                catalyst_as_of=current_time,
                evaluation_mode=evaluation_mode,
                valuation_prices={item["symbol"]: {**item.get("technical_options", {}),
                    "sector_id": item.get("sector", "UNKNOWN")} for item in ready_items},
            )
        )
    
        # =================================================
    # 6. Production Multi-Channel Decision Engine
    # =================================================

    if not use_fundamentals and use_announcements:
        for bucket in ("qualified", "watchlist", "rejected"):
            for record in scan_result.get(bucket, []):
                catalyst_options = ({"mode": evaluation_mode, "evaluation_time": current_time}
                                    if evaluation_mode is not None else {"as_of": current_time})
                result = catalyst_service.analyze(record["symbol"], results_state="DISABLED",
                                                  **catalyst_options)
                record["catalyst_evidence"] = result.as_decision_evidence()
                record["catalyst_analysis"] = result.as_decision_evidence()

    if news_service is not None:
        from app.news.service import apply_news_overlay
        scan_result = apply_news_overlay(scan_result, news_service,
            evaluation_time=current_time, mode=evaluation_mode or "LIVE", boundary=news_time_boundary)

    if not use_fundamentals:
        for bucket in ("qualified", "watchlist", "rejected"):
            scan_result[bucket] = [apply_valuation(record, evaluation_time=current_time,
                mode=evaluation_mode or "LIVE") for record in scan_result.get(bucket, [])]

    scan_result = (
        _apply_decision_engine(
            scan_result
        )
    )
    
    scanner_blocked = (
        scan_result.get(
            "blocked",
            [],
        )
    )

    # =================================================
    # 6. Combine Blocks
    # =================================================

    all_blocked = (
        list(
            builder_blocked
        )
        + list(
            scanner_blocked
        )
    )

    # =================================================
    # 7. Next Session Plan
    # =================================================

    analyzed_records = (
        list(
            scan_result.get(
                "qualified",
                [],
            )
        )
        + list(
            scan_result.get(
                "watchlist",
                [],
            )
        )
        + list(
            scan_result.get(
                "rejected",
                [],
            )
        )
    )

    closed_records = [
        record

        for record
        in analyzed_records

        if str(
            record.get(
                "market_session",
                "",
            )
        ).strip().upper()

        in {
            "CLOSED",
            "POST_CLOSE",
            "CLOSED_WEEKEND",
            "CLOSED_HOLIDAY",
            "SPECIAL_CLOSED",
        }
    ]

    next_session = (
        build_next_session_plans(
            closed_records
        )
    )

    # Discovery is intentionally applied after the Decision Engine.  It reads
    # the final execution state for display only and never mutates the decision,
    # trade plan, or execution buckets.
    if scan_context is not None:
        scan_context.decorate(analyzed_records)
    apply_forecast_to_records(analyzed_records, evaluation_time=current_time,
        mode=evaluation_mode or "LIVE", scan_items=ready_items)
    discovery_v1_candidates = apply_discovery_v1(
        analyzed_records,
        evaluation_time=current_time,
        strict_replay=evaluation_mode == "HISTORICAL_REPLAY",
    )

    from app.technical_v2.outputs import execution_buckets
    authoritative_buckets = execution_buckets(analyzed_records, all_blocked)
    if technical_state_store is not None:
        for record in analyzed_records:
            if record.get("technical_v2"):
                technical_state_store[record["symbol"]] = record["technical_v2"]["lifecycle_checkpoint"]

    # =================================================
    # 8. Final Result
    # =================================================

    return {
        "execution_buckets": authoritative_buckets,
        "discovery_candidates": sorted([r for r in analyzed_records if r.get("discovery",{}).get("retained")],
            key=lambda r:(-r["discovery"]["score"],r["symbol"])),
        "discovery_v1_candidates": discovery_v1_candidates,
        "legacy_bucket_contract": "qualified/watchlist/rejected are legacy qualification audit; use execution_buckets",
        "qualified": (
            scan_result.get(
                "qualified",
                [],
            )
        ),

        "watchlist": (
            scan_result.get(
                "watchlist",
                [],
            )
        ),

        "rejected": (
            scan_result.get(
                "rejected",
                [],
            )
        ),

        "blocked": (
            all_blocked
        ),

        "qualified_count": (
            scan_result.get(
                "qualified_count",
                0,
            )
        ),

        "watchlist_count": (
            scan_result.get(
                "watchlist_count",
                0,
            )
        ),

        "rejected_count": (
            scan_result.get(
                "rejected_count",
                0,
            )
        ),

        "blocked_count": len(
            all_blocked
        ),

        "analyzed_count": (
            scan_result.get(
                "analyzed_count",
                0,
            )
        ),

        "total_count": len(
            symbols
        ),

        "builder_ready_count": (
            build_result.get(
                "ready_count",
                len(
                    ready_items
                ),
            )
        ),

        "builder_blocked_count": (
            build_result.get(
                "blocked_count",
                len(
                    builder_blocked
                ),
            )
        ),

        "fundamentals_enabled": (
            bool(
                use_fundamentals
            )
        ),

        "next_session": (
            next_session
        ),
    }
