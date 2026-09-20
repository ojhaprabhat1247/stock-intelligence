from dataclasses import asdict


def rotation_output(results):
    """Bounded per-sector summary, no constituent/breadth estimates."""
    ordered = sorted(results, key=lambda item: item.sector_id)
    return {
        "sectors": [asdict(item) for item in ordered],
        "available_count": sum(item.state != "UNAVAILABLE" for item in ordered),
        "requested_count": len(ordered),
        "breadth_status": "UNAVAILABLE_NO_VERIFIED_CONSTITUENTS",
        "execution_authority": False,
    }
