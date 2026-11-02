"""Formatters for transforming DailyExecutiveDigest into channel-specific notification payloads."""
from typing import Any, Dict
from app.daily_pipeline.briefing import DailyExecutiveDigest


class AlertFormatter:
    """Formats executive intelligence digests into channel-specific layouts."""

    @staticmethod
    def to_telegram(digest: DailyExecutiveDigest) -> str:
        """Formatted text suitable for Telegram bot messages."""
        lines = [
            f"📊 *STOCK INTELLIGENCE BRIEFING: {digest.session_date}*",
            f"📅 Next Open: `{digest.next_session_date}` | Status: *{digest.archive_status}*",
            "",
            "💼 *Portfolio Health:*",
            f"• Total Equity: `INR {digest.portfolio_equity:,.2f}`",
            f"• Cash Buffer: `INR {digest.portfolio_cash:,.2f}`",
            f"• Session PnL: `INR {digest.portfolio_daily_pnl:+,.2f}`",
            f"• Max Drawdown: `-{digest.portfolio_drawdown_pct:.2f}%`",
            f"• Open Positions: `{digest.active_positions_count}`",
            "",
            f"🎯 *Model Signals ({digest.total_symbols_evaluated} Evaluated):*",
            f"🟢 BUY: *{digest.signals_summary.get('BUY', 0)}* | 🔴 SELL: *{digest.signals_summary.get('SELL', 0)}* | ⚪ HOLD: *{digest.signals_summary.get('HOLD', 0)}*",
        ]

        if digest.top_conviction_picks:
            lines.append("\n🌟 *Top High-Conviction Opportunities:*")
            for p in digest.top_conviction_picks[:5]:
                sym = p.get("symbol")
                act = p.get("action")
                conv = p.get("conviction", 0.0)
                pup = p.get("p_up", 0.0)
                lines.append(f"• *{sym}* [{act}] Conviction: *{conv:+.2f}* (P_Up: {pup:.2f})")

        if digest.staged_orders:
            lines.append("\n⚡ *Staged Morning Orders (MOO):*")
            for o in digest.staged_orders[:5]:
                sl = f"SL: {o.stop_loss_price:,.2f}" if o.stop_loss_price else "SL: N/A"
                tp = f"TP: {o.take_profit_price:,.2f}" if o.take_profit_price else "TP: N/A"
                lines.append(
                    f"• *[{o.action}] {o.symbol}* x {o.quantity} @ ~INR {o.estimated_price:,.2f} ({sl}, {tp})"
                )
        else:
            lines.append("\n⚡ *Staged Orders:* No execution orders staged for tomorrow open.")

        return "\n".join(lines)

    @staticmethod
    def to_discord_embed(digest: DailyExecutiveDigest) -> Dict[str, Any]:
        """Discord webhook JSON structure with rich embed card."""
        color = 0x2ECC71 if digest.archive_status in ("CONTINUOUS_NO_GAPS", "AUTO_HEALED", "HEALTHY") else 0xF39C12

        fields = [
            {
                "name": "💼 Portfolio Standing",
                "value": f"**Equity:** INR {digest.portfolio_equity:,.2f}\n**Cash:** INR {digest.portfolio_cash:,.2f}\n**PnL:** INR {digest.portfolio_daily_pnl:+,.2f} (DD: -{digest.portfolio_drawdown_pct:.2f}%)",
                "inline": True,
            },
            {
                "name": "🎯 Signals Summary",
                "value": f"**BUY:** {digest.signals_summary.get('BUY', 0)}\n**SELL:** {digest.signals_summary.get('SELL', 0)}\n**HOLD:** {digest.signals_summary.get('HOLD', 0)}",
                "inline": True,
            },
        ]

        if digest.top_conviction_picks:
            picks_str = "\n".join(
                f"`{p.get('symbol')}`: **{p.get('action')}** (Conv: {p.get('conviction', 0.0):+.2f})"
                for p in digest.top_conviction_picks[:5]
            )
            fields.append({"name": "🌟 Top Model Picks", "value": picks_str, "inline": False})

        if digest.staged_orders:
            orders_str = "\n".join(
                f"**[{o.action}] {o.symbol}** x {o.quantity} (~INR {o.estimated_price:,.2f})"
                for o in digest.staged_orders[:5]
            )
            fields.append({"name": "⚡ Staged Morning Orders (MOO)", "value": orders_str, "inline": False})

        return {
            "embeds": [
                {
                    "title": f"📈 Stock Intelligence Daily Briefing: {digest.session_date}",
                    "description": f"Next Session: `{digest.next_session_date}` (Market-on-Open Execution)\nArchive Health: `{digest.archive_status}`",
                    "color": color,
                    "fields": fields,
                    "footer": {"text": f"Generated: {digest.generated_at}"},
                }
            ]
        }

    @staticmethod
    def to_html_email(digest: DailyExecutiveDigest) -> str:
        """Clean HTML email layout with styling."""
        html = f"""
        <html>
        <head>
            <style>
                body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #222; background-color: #f7f9fa; margin: 0; padding: 20px; }}
                .card {{ background: #fff; border-radius: 8px; padding: 24px; max-width: 650px; margin: auto; box-shadow: 0 2px 4px rgba(0,0,0,0.08); }}
                h1 {{ font-size: 20px; color: #111; margin-top: 0; }}
                .badge {{ display: inline-block; padding: 4px 8px; border-radius: 4px; font-weight: bold; font-size: 12px; }}
                .badge-green {{ background: #e6f4ea; color: #137333; }}
                .badge-yellow {{ background: #fef7e0; color: #b06000; }}
                table {{ width: 100%; border-collapse: collapse; margin-top: 12px; }}
                th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #eee; font-size: 13px; }}
                th {{ background-color: #fafafa; font-weight: 600; }}
            </style>
        </head>
        <body>
            <div class="card">
                <h1>Daily Executive Intelligence: {digest.session_date}</h1>
                <p>Status: <span class="badge badge-green">{digest.archive_status}</span> | Next Session: <b>{digest.next_session_date}</b></p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 16px 0;" />
                <h3>Portfolio Standing</h3>
                <p>Equity: <b>INR {digest.portfolio_equity:,.2f}</b> | Cash Buffer: <b>INR {digest.portfolio_cash:,.2f}</b> | Daily PnL: <b>INR {digest.portfolio_daily_pnl:+,.2f}</b></p>
                <h3>Staged Orders for Tomorrow Morning (MOO)</h3>
                <table>
                    <thead>
                        <tr><th>Symbol</th><th>Action</th><th>Qty</th><th>Est Price</th><th>Stop Loss</th><th>Take Profit</th></tr>
                    </thead>
                    <tbody>
        """
        if not digest.staged_orders:
            html += "<tr><td colspan='6' style='text-align: center; color: #888;'>No orders queued</td></tr>"
        else:
            for o in digest.staged_orders:
                sl = f"INR {o.stop_loss_price:,.2f}" if o.stop_loss_price else "-"
                tp = f"INR {o.take_profit_price:,.2f}" if o.take_profit_price else "-"
                html += f"<tr><td><b>{o.symbol}</b></td><td>{o.action}</td><td>{o.quantity}</td><td>INR {o.estimated_price:,.2f}</td><td>{sl}</td><td>{tp}</td></tr>"

        html += f"""
                    </tbody>
                </table>
                <p style="font-size: 11px; color: #888; margin-top: 24px;">Generated at: {digest.generated_at}</p>
            </div>
        </body>
        </html>
        """
        return html
