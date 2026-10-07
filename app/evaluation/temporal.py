"""Reuse the existing purged TimeSplit and WalkForwardFold contracts."""
from app.backtesting.models import TimeSplit, utc


def partition(rows, split):
    if not isinstance(split, TimeSplit):
        raise TypeError("Explicit chronological TimeSplit required; shuffled CV unsupported")
    output = {"TRAIN": [], "VALIDATION": [], "TEST": []}
    excluded = []
    for row in rows:
        at = utc(row["evaluation_time"])
        for name in output:
            window = getattr(split, name.lower())
            if window.start <= at <= window.end:
                available = utc(row["outcome"]["label_available_at"])
                # Rows assigned by forecast time; labels must also satisfy purge.
                if window.labels_end is not None and available > window.labels_end:
                    excluded.append({"snapshot_id": row["snapshot_id"], "horizon": row["horizon"],
                                     "split": name, "reason": "LABEL_AFTER_SPLIT_MATURITY_CUTOFF"})
                else:
                    output[name].append(row)
                break
        else:
            excluded.append({"snapshot_id": row["snapshot_id"], "horizon": row["horizon"],
                             "split": None, "reason": "OUTSIDE_SPLIT_WINDOWS"})
    for group in output.values():
        group.sort(key=lambda r: (utc(r["evaluation_time"]), r["symbol"], r["snapshot_id"], r["horizon"]))
    return output, excluded
