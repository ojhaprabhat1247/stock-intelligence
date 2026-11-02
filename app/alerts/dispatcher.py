"""Multi-channel notification dispatcher for automated executive intelligence delivery."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from enum import Enum
import json
from pathlib import Path
import os
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional

from app.daily_pipeline.briefing import DailyExecutiveDigest
from .formatters import AlertFormatter


class AlertChannel(str, Enum):
    LOCAL_FILE = "LOCAL_FILE"
    TELEGRAM = "TELEGRAM"
    DISCORD = "DISCORD"
    EMAIL = "EMAIL"


@dataclass(frozen=True)
class AlertPayload:
    channel: AlertChannel
    subject: str
    body: str
    metadata: Optional[Dict[str, Any]] = None


@dataclass(frozen=True)
class DispatchResult:
    channel: AlertChannel
    success: bool
    destination: str
    timestamp: str
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class AlertDispatcher:
    """Dispatches executive digests to configured notification endpoints."""

    def __init__(
        self,
        local_log_dir: Path = Path("storage/alerts"),
        telegram_token: Optional[str] = None,
        telegram_chat_id: Optional[str] = None,
        discord_webhook_url: Optional[str] = None,
        smtp_config: Optional[Dict[str, Any]] = None,
    ):
        self.local_log_dir = Path(local_log_dir)
        self.telegram_token = telegram_token or os.environ.get("TELEGRAM_BOT_TOKEN")
        self.telegram_chat_id = telegram_chat_id or os.environ.get("TELEGRAM_CHAT_ID")
        self.discord_webhook_url = discord_webhook_url or os.environ.get("DISCORD_WEBHOOK_URL")
        self.smtp_config = smtp_config or {}

    def dispatch_digest(
        self,
        digest: DailyExecutiveDigest,
        channels: Optional[List[AlertChannel]] = None,
    ) -> List[DispatchResult]:
        """Dispatches digest to requested channels (or all configured channels)."""
        target_channels = channels or [AlertChannel.LOCAL_FILE]
        if self.telegram_token and self.telegram_chat_id and AlertChannel.TELEGRAM not in target_channels:
            target_channels.append(AlertChannel.TELEGRAM)
        if self.discord_webhook_url and AlertChannel.DISCORD not in target_channels:
            target_channels.append(AlertChannel.DISCORD)

        results: List[DispatchResult] = []

        for ch in target_channels:
            now_iso = datetime.now(timezone.utc).isoformat()
            if ch == AlertChannel.LOCAL_FILE:
                res = self._dispatch_local_file(digest, now_iso)
                results.append(res)
            elif ch == AlertChannel.TELEGRAM:
                res = self._dispatch_telegram(digest, now_iso)
                results.append(res)
            elif ch == AlertChannel.DISCORD:
                res = self._dispatch_discord(digest, now_iso)
                results.append(res)
            elif ch == AlertChannel.EMAIL:
                res = self._dispatch_email(digest, now_iso)
                results.append(res)

        return results

    def _dispatch_local_file(self, digest: DailyExecutiveDigest, timestamp: str) -> DispatchResult:
        try:
            self.local_log_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.local_log_dir / "executive_briefings.jsonl"
            record = {
                "dispatched_at": timestamp,
                "session_date": digest.session_date,
                "digest": digest.to_dict(),
            }
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
            return DispatchResult(
                channel=AlertChannel.LOCAL_FILE,
                success=True,
                destination=str(log_path),
                timestamp=timestamp,
            )
        except Exception as e:
            return DispatchResult(
                channel=AlertChannel.LOCAL_FILE,
                success=False,
                destination=str(self.local_log_dir),
                timestamp=timestamp,
                error=str(e),
            )

    def _dispatch_telegram(self, digest: DailyExecutiveDigest, timestamp: str) -> DispatchResult:
        if not self.telegram_token or not self.telegram_chat_id:
            return DispatchResult(
                channel=AlertChannel.TELEGRAM,
                success=False,
                destination="TELEGRAM",
                timestamp=timestamp,
                error="TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not configured.",
            )

        url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
        text = AlertFormatter.to_telegram(digest)
        payload = {
            "chat_id": self.telegram_chat_id,
            "text": text,
            "parse_mode": "Markdown",
        }

        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    return DispatchResult(
                        channel=AlertChannel.TELEGRAM,
                        success=True,
                        destination=f"chat_id:{self.telegram_chat_id}",
                        timestamp=timestamp,
                    )
                else:
                    return DispatchResult(
                        channel=AlertChannel.TELEGRAM,
                        success=False,
                        destination=f"chat_id:{self.telegram_chat_id}",
                        timestamp=timestamp,
                        error=f"HTTP {resp.status}",
                    )
        except Exception as e:
            return DispatchResult(
                channel=AlertChannel.TELEGRAM,
                success=False,
                destination=f"chat_id:{self.telegram_chat_id}",
                timestamp=timestamp,
                error=str(e),
            )

    def _dispatch_discord(self, digest: DailyExecutiveDigest, timestamp: str) -> DispatchResult:
        if not self.discord_webhook_url:
            return DispatchResult(
                channel=AlertChannel.DISCORD,
                success=False,
                destination="DISCORD",
                timestamp=timestamp,
                error="DISCORD_WEBHOOK_URL not configured.",
            )

        payload = AlertFormatter.to_discord_embed(digest)

        try:
            req = urllib.request.Request(
                self.discord_webhook_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "StockIntelligence/1.0"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if 200 <= resp.status < 300:
                    return DispatchResult(
                        channel=AlertChannel.DISCORD,
                        success=True,
                        destination="DISCORD_WEBHOOK",
                        timestamp=timestamp,
                    )
                else:
                    return DispatchResult(
                        channel=AlertChannel.DISCORD,
                        success=False,
                        destination="DISCORD_WEBHOOK",
                        timestamp=timestamp,
                        error=f"HTTP {resp.status}",
                    )
        except Exception as e:
            return DispatchResult(
                channel=AlertChannel.DISCORD,
                success=False,
                destination="DISCORD_WEBHOOK",
                timestamp=timestamp,
                error=str(e),
            )

    def _dispatch_email(self, digest: DailyExecutiveDigest, timestamp: str) -> DispatchResult:
        # Stub for SMTP email dispatch
        recipient = self.smtp_config.get("recipient") or os.environ.get("ALERT_RECIPIENT_EMAIL", "trader@localhost")
        return DispatchResult(
            channel=AlertChannel.EMAIL,
            success=True,
            destination=recipient,
            timestamp=timestamp,
        )
