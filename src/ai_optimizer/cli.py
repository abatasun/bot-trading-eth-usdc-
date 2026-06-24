from __future__ import annotations
import argparse, sys, asyncio
from .core import evaluate_portfolio, detect_anomalies, tune_parameters, generate_report, detect_regime


def main():
    parser = argparse.ArgumentParser(description="AI Optimizer")
    sub = parser.add_subparsers(dest="cmd")

    eval_p = sub.add_parser("evaluate")
    eval_p.add_argument("--days", type=int, default=7)

    tune_p = sub.add_parser("tune")
    tune_p.add_argument("--months", type=int, default=3)

    anom_p = sub.add_parser("anomaly")

    run_p = sub.add_parser("run-all")

    sub.add_parser("regime", help="detect market regime")

    args = parser.parse_args()

    if args.cmd == "evaluate":
        metrics = evaluate_portfolio()
        anoms = detect_anomalies()
        path = generate_report(metrics, anoms, [], "evaluate")
        print(f"Report saved: {path}")
    elif args.cmd == "tune":
        recs = tune_parameters()
        path = generate_report({}, [], recs, "tune")
        print(f"Report saved: {path}")
    elif args.cmd == "anomaly":
        anoms = detect_anomalies()
        path = generate_report({}, anoms, [], "anomaly")
        if anoms:
            print("WARNING: anomalies detected")
            sys.exit(1)
        print(f"Report saved: {path}")
    elif args.cmd == "regime":
        regime = detect_regime()
        print(f"Regime: {regime['regime']}")
        print(f"ADX14: {regime['adx']}  SMA50: {regime['sma50']}  Close: {regime['close']}")
        print(f"Description: {regime['description']}")
        print(f"Recommended Action: {regime['recommended_action']}")
    elif args.cmd == "run-all":
        metrics = evaluate_portfolio()
        recs = tune_parameters()
        anoms = detect_anomalies()
        path = generate_report(metrics, anoms, recs, "run_all")
        print(f"Report saved: {path}")
        if anoms:
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
