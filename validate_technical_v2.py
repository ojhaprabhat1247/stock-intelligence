"""Small real-provider plumbing validation; never an accuracy/backtest claim."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch
from app.analysis.market_scan_runner import run_market_scan
from app.data.symbol_universe import get_stock_config


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--provider",default="YAHOO",choices=["YAHOO","ANGEL_ONE"])
    parser.add_argument("--period",default="1y")
    args=parser.parse_args()
    def validation_config(symbol):
        if symbol=="BEL":
            # Explicit validation-only identity. No defensible default sector index
            # is asserted; missing sector must remain unavailable.
            return dict(symbol="BEL",exchange="NSE",sector="VALIDATION_UNMAPPED",
                market_benchmark="^NSEI",sector_benchmark=None)
        return get_stock_config(symbol)
    with patch("app.technical_v2.data_builder.get_stock_config",validation_config):
        result=run_market_scan(["RELIANCE","BEL","TCS","TATASTEEL"],100000,.5,
            provider=args.provider,technical_version="V2",period=args.period)
    records=[r for name in ("qualified","watchlist","rejected") for r in result[name]]
    report=dict(purpose="REAL_PROVIDER_PLUMBING_NOT_PREDICTIVE_ACCURACY",provider=args.provider,
        results=[dict(symbol=r["symbol"],execution=r["decision_state"],discovery=r["discovery"],
            technical=r["technical_v2"],trade_plan=r["trade_plan"],sources=r["data_sources"],
            timestamps=r["data_timestamps"]) for r in records],blocked=result["blocked"],
        all_requested_analyzed=len(records)==4)
    Path("technical_v2_real_validation.json").write_text(json.dumps(report,indent=2,default=str,allow_nan=False),encoding="utf-8")
    print(json.dumps(dict(provider=args.provider,analyzed=len(records),
        states=[dict(symbol=r["symbol"],discovery=r["discovery"]["state"],execution=r["decision_state"],
            setup=r["technical_v2"]["lifecycle"]["state"]) for r in records],blocked=result["blocked"]),indent=2,default=str))


if __name__=="__main__":
    main()
