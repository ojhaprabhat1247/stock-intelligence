"""Operational diagnostics, health checks, and system maintenance utilities."""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .doctor import (
        CheckStatus,
        DiagnosticCheck,
        DiagnosticScorecard,
        SystemDoctor,
        run_doctor_cli,
    )


def __getattr__(name: str):
    if name in (
        "CheckStatus",
        "DiagnosticCheck",
        "DiagnosticScorecard",
        "SystemDoctor",
        "run_doctor_cli",
    ):
        import importlib

        mod = importlib.import_module(".doctor", __name__)
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CheckStatus",
    "DiagnosticCheck",
    "DiagnosticScorecard",
    "SystemDoctor",
    "run_doctor_cli",
]
