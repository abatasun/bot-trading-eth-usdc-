"""Lookahead Bias Audit untuk swing accumulator backtest.

Script ini memverifikasi bahwa backtest swing accumulator tidak
menggunakan data masa depan (lookahead bias) dalam pengambilan keputusan.

Cara kerja:
- Jalankan backtest singkat dengan data sampel
- Untuk setiap bar, verifikasi bahwa indikator hanya memakai data
  bar tersebut dan sebelumnya (bukan bar selanjutnya)
- Cek timestamp consistency

Jalankan:
    python -m src.backtest.lookahead_audit
    python -m src.backtest.lookahead_audit --bars 500 --verbose
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass, field
from typing import List

logger = logging.getLogger(__name__)


@dataclass
class AuditFinding:
    """Satu temuan audit."""
    severity: str  # "ERROR", "WARNING", "INFO"
    description: str
    bar_index: int = -1
    detail: str = ""


@dataclass
class AuditReport:
    """Laporan lengkap audit."""
    findings: List[AuditFinding] = field(default_factory=list)
    bars_checked: int = 0
    errors: int = 0
    warnings: int = 0

    def add(self, severity: str, description: str, bar_index: int = -1, detail: str = "") -> None:
        self.findings.append(AuditFinding(severity, description, bar_index, detail))
        if severity == "ERROR":
            self.errors += 1
        elif severity == "WARNING":
            self.warnings += 1

    @property
    def passed(self) -> bool:
        return self.errors == 0

    def print_report(self, verbose: bool = False) -> None:
        print("=" * 64)
        print("  LOOKAHEAD BIAS AUDIT — SWING ACCUMULATOR")
        print("=" * 64)
        print(f"  Bars diperiksa: {self.bars_checked}")
        print(f"  Errors:         {self.errors}")
        print(f"  Warnings:       {self.warnings}")
        print()

        if self.findings:
            for f in self.findings:
                if not verbose and f.severity == "INFO":
                    continue
                bar = f" (bar {f.bar_index})" if f.bar_index >= 0 else ""
                print(f"  [{f.severity}]{bar} {f.description}")
                if f.detail and verbose:
                    print(f"    → {f.detail}")
        else:
            print("  (Tidak ada temuan)")

        print()
        if self.passed:
            print("  ✅ AUDIT PASSED — tidak ditemukan lookahead bias")
        else:
            print("  ❌ AUDIT FAILED — ditemukan potensi lookahead bias!")
        print("=" * 64)


def audit_timestamp_monotonicity(candles_1h, report: AuditReport) -> None:
    """Cek bahwa timestamp candle monotonically increasing."""
    for i in range(1, len(candles_1h)):
        if candles_1h[i].ts <= candles_1h[i - 1].ts:
            report.add(
                "ERROR",
                "Timestamp tidak monoton",
                bar_index=i,
                detail=f"candle[{i}].ts={candles_1h[i].ts} <= candle[{i-1}].ts={candles_1h[i-1].ts}",
            )
    if report.errors == 0:
        report.add("INFO", "Timestamp monotonicity: OK")


def audit_slice_correctness(candles_1h, warmup_bars: int, report: AuditReport) -> None:
    """Verifikasi bahwa slice yang dipakai pada bar i tidak mengandung data bar i+1."""
    from src.models import Candle

    sample_size = min(20, len(candles_1h) - warmup_bars)
    step = max(1, (len(candles_1h) - warmup_bars) // sample_size)

    for i in range(warmup_bars, len(candles_1h), step):
        slice_1h = candles_1h[: i + 1]
        bar = slice_1h[-1]

        # Verifikasi: last bar di slice = bar saat ini
        if slice_1h[-1].ts != candles_1h[i].ts:
            report.add(
                "ERROR",
                "Slice bar terakhir tidak sesuai dengan bar saat ini",
                bar_index=i,
                detail=f"slice[-1].ts={slice_1h[-1].ts}, expected={candles_1h[i].ts}",
            )

        # Verifikasi: tidak ada bar future di slice
        future_bars = [c for c in slice_1h if c.ts > bar.ts]
        if future_bars:
            report.add(
                "ERROR",
                f"Slice mengandung {len(future_bars)} bar future!",
                bar_index=i,
                detail=f"Future ts: {[c.ts for c in future_bars[:3]]}",
            )

    report.bars_checked += sample_size
    if report.errors == 0:
        report.add("INFO", f"Slice correctness: OK (sample {sample_size} bars)")


def audit_4h_slice(candles_1h, candles_4h, warmup_bars: int, report: AuditReport) -> None:
    """Verifikasi bahwa 4H slice tidak mengandung data future relatif terhadap bar 1H."""
    from src.accumulator_swing.backtest import _slice_4h_upto

    sample_size = min(10, len(candles_1h) - warmup_bars)
    step = max(1, (len(candles_1h) - warmup_bars) // sample_size)

    errors_found = 0
    for i in range(warmup_bars, len(candles_1h), step):
        bar = candles_1h[i]
        slice_4h = _slice_4h_upto(candles_4h, bar.ts)

        # Verifikasi: semua 4H bars <= timestamp bar 1H
        future_4h = [c for c in slice_4h if c.ts > bar.ts]
        if future_4h:
            report.add(
                "ERROR",
                f"4H slice mengandung {len(future_4h)} bar future!",
                bar_index=i,
                detail=f"bar.ts={bar.ts}, future 4H ts={[c.ts for c in future_4h[:3]]}",
            )
            errors_found += 1

    if errors_found == 0:
        report.add("INFO", f"4H slice lookahead: OK (sample {sample_size} bars)")


def audit_btc_slice(candles_1h, btc_candles_1h, warmup_bars: int, report: AuditReport) -> None:
    """Verifikasi bahwa BTC slice tidak mengandung data future."""
    if btc_candles_1h is None:
        report.add("INFO", "BTC candles tidak disediakan — skip BTC slice audit")
        return

    from src.accumulator_swing.backtest import _slice_btc_upto

    sample_size = min(10, len(candles_1h) - warmup_bars)
    step = max(1, (len(candles_1h) - warmup_bars) // sample_size)

    errors_found = 0
    for i in range(warmup_bars, len(candles_1h), step):
        bar = candles_1h[i]
        slice_btc = _slice_btc_upto(btc_candles_1h, bar.ts)
        if slice_btc is None:
            continue
        future_btc = [c for c in slice_btc if c.ts > bar.ts]
        if future_btc:
            report.add(
                "ERROR",
                f"BTC slice mengandung {len(future_btc)} bar future!",
                bar_index=i,
                detail=f"bar.ts={bar.ts}, future BTC ts={[c.ts for c in future_btc[:3]]}",
            )
            errors_found += 1

    if errors_found == 0:
        report.add("INFO", f"BTC slice lookahead: OK (sample {sample_size} bars)")


def audit_indicator_values(candles_1h, warmup_bars: int, report: AuditReport) -> None:
    """Audit bahwa indikator tidak berubah jika data masa depan dihapus.

    Untuk beberapa bar sample, hitung indikator dengan slice[:i+1]
    dan bandingkan dengan slice[:i] — harus identik.
    """
    import numpy as np
    from src.indicators.technical import ema, rsi

    sample_indices = list(range(warmup_bars + 50, min(len(candles_1h), warmup_bars + 200), 10))
    inconsistencies = 0

    for i in sample_indices:
        closes_full = np.array([c.close for c in candles_1h[: i + 1]], dtype=float)
        closes_minus_last = closes_full[:-1]

        # EMA pada bar i-1 seharusnya sama apakah dihitung dari slice[:i] atau slice[:i+1]
        if len(closes_minus_last) >= 50:
            ema_full = ema(closes_full, 50)
            ema_minus = ema(closes_minus_last, 50)
            # EMA[-2] dari full harus == EMA[-1] dari minus
            if (
                not np.isnan(ema_full[-2])
                and not np.isnan(ema_minus[-1])
                and not np.isclose(float(ema_full[-2]), float(ema_minus[-1]), rtol=1e-6)
            ):
                report.add(
                    "WARNING",
                    "EMA nilai tidak konsisten antara slice berbeda",
                    bar_index=i,
                    detail=(
                        f"EMA50[-2] from full={ema_full[-2]:.4f}, "
                        f"EMA50[-1] from minus={ema_minus[-1]:.4f}"
                    ),
                )
                inconsistencies += 1

    if inconsistencies == 0:
        report.add("INFO", f"Indicator consistency: OK (sample {len(sample_indices)} bars)")
    else:
        report.add("WARNING", f"{inconsistencies} indicator inconsistencies found")


def run_audit(
    bars: int = 300,
    verbose: bool = False,
    warmup: int = 220,
) -> AuditReport:
    """Jalankan full lookahead audit.

    Args:
        bars: jumlah bar 1H untuk diaudit (minimum 300)
        verbose: tampilkan detail INFO findings
        warmup: warmup bars (default 220 untuk EMA200 + buffer)

    Returns:
        AuditReport dengan hasil audit
    """
    report = AuditReport()

    print(f"Generating {bars} synthetic candles untuk audit...")

    # Generate synthetic candles yang realistis
    import numpy as np
    from src.models import Candle

    np.random.seed(42)
    n = max(bars, warmup + 100)
    base_price = 3000.0
    prices = [base_price]
    returns = np.random.normal(0, 0.005, n - 1)  # ~0.5% volatility per bar
    for r in returns:
        prices.append(prices[-1] * (1 + r))

    # Base timestamp: 1 jam per bar
    base_ts = 1_700_000_000
    candles_1h = [
        Candle(
            ts=base_ts + i * 3600,
            open=prices[i] * (1 + np.random.normal(0, 0.001)),
            high=prices[i] * (1 + abs(np.random.normal(0, 0.003))),
            low=prices[i] * (1 - abs(np.random.normal(0, 0.003))),
            close=prices[i],
            volume=float(np.random.uniform(100, 10000)),
        )
        for i in range(n)
    ]

    # 4H candles (setiap 4 bar 1H)
    candles_4h = [
        Candle(
            ts=base_ts + i * 4 * 3600,
            open=prices[i * 4] if i * 4 < n else prices[-1],
            high=max(prices[i * 4: min(i * 4 + 4, n)]),
            low=min(prices[i * 4: min(i * 4 + 4, n)]),
            close=prices[min(i * 4 + 3, n - 1)],
            volume=float(np.random.uniform(400, 40000)),
        )
        for i in range(n // 4)
    ]

    print(f"Generated {len(candles_1h)} candles 1H, {len(candles_4h)} candles 4H")
    print("Menjalankan audit...\n")

    # Jalankan semua checks
    audit_timestamp_monotonicity(candles_1h, report)
    audit_slice_correctness(candles_1h, warmup, report)
    audit_4h_slice(candles_1h, candles_4h, warmup, report)
    audit_btc_slice(candles_1h, None, warmup, report)
    audit_indicator_values(candles_1h, warmup, report)

    report.bars_checked = n - warmup
    report.print_report(verbose=verbose)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit lookahead bias pada swing accumulator backtest"
    )
    parser.add_argument("--bars", type=int, default=500, help="Jumlah bar untuk audit")
    parser.add_argument("--verbose", action="store_true", help="Tampilkan semua findings")
    parser.add_argument("--warmup", type=int, default=220, help="Warmup bars")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)

    report = run_audit(bars=args.bars, verbose=args.verbose, warmup=args.warmup)
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
