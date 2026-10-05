"""Compact run-level audit. The milestone report documents the full contract."""
from pathlib import Path


def write_run_report(directory, manifest, metrics):
    lines = [f"# Replay run {manifest['run_id']}", "", f"Status: {manifest['status']}", "",
        f"Universe: {manifest['universe_mode']}; survivorship: {', '.join(manifest['survivorship_status'])}.",
        f"Snapshots: {manifest['replay_snapshot_count']}; labels: {manifest['forward_label_count']} "
        f"({manifest['available_forward_label_count']} available); failures: {manifest['failure_count']}.", "",
        "Research evaluation only. Heuristic priors remain uncalibrated. No simulated fills or trading P&L.", "",
        "| Horizon | Forecast samples | Brier | Log loss | Discovery winners | Winner recall |",
        "|---|---:|---:|---:|---:|---:|"]
    for horizon, values in metrics["horizons"].items():
        f, d = values["forecast"], values["discovery"]
        lines.append(f"| {horizon} | {f['sample_count']} | {f['brier_score_sum_over_classes']} | "
            f"{f['multiclass_log_loss']} | {d['winner_count']} | {d['winner_recall']} |")
    lines.extend(["", "Unavailable metrics are null, never zero performance.", "", "## Limitations", ""])
    lines.extend("- " + item for item in manifest["known_limitations"])
    (Path(directory) / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
