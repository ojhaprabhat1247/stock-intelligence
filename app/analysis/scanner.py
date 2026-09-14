def rank_scan_results(
    results: list[dict],
) -> dict:

    if not isinstance(results, list):
        raise ValueError(
            "Results must be a list."
        )

    qualified = []
    watchlist = []
    rejected = []

    for item in results:

        decision = item.get(
            "decision"
        )

        ranking_score = float(
            item.get(
                "ranking_score",
                0.0,
            )
        )

        item["ranking_score"] = (
            ranking_score
        )

        if decision == "QUALIFIED":
            qualified.append(item)

        elif decision == "WATCHLIST":
            watchlist.append(item)

        else:
            rejected.append(item)

    # -------------------------
    # QUALIFIED ranking
    # -------------------------

    qualified.sort(
        key=lambda item: (
            float(
                item.get(
                    "ranking_score",
                    0.0,
                )
            ),
            float(
                item.get(
                    "leader_score",
                    0.0,
                )
            ),
            float(
                item.get(
                    "rr1",
                    0.0,
                )
            ),
        ),
        reverse=True,
    )

    # -------------------------
    # WATCHLIST ranking
    # -------------------------

    watchlist.sort(
        key=lambda item: (
            float(
                item.get(
                    "ranking_score",
                    0.0,
                )
            ),
            float(
                item.get(
                    "leader_score",
                    0.0,
                )
            ),
        ),
        reverse=True,
    )

    return {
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

        "total_count": len(
            results
        ),
    }