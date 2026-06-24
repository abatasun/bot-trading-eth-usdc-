"""Validation Gate untuk ML Scalper live mode.

Mencegah ML Scalper masuk live mode sebelum walk-forward backtest
dijalankan dan hasilnya melewati semua kriteria minimum.

Kriteria (semua harus terpenuhi):
1. positive_folds_pct >= 70%   (minimal 70% fold menguntungkan)
2. total_return_pct > 0         (total return positif)
3. max_drawdown_pct <= 30%      (drawdown tidak terlalu dalam)
4. total_trades >= 20           (sample trade cukup untuk statistik)
5. sharpe_ratio >= 0.3          (return adjusted untuk risk)
6. Backtest dijalankan < 14 hari yang lalu (tidak stale)

Cara pakai:
    from src.ml_scalper.validation_gate import check_live_ready
    gate = check_live_ready(backtest_result)
    if not gate.passed:
        raise RuntimeError(f"Live blocked: {gate.summary()}")
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Path default untuk menyimpan hasil validasi
_DEFAULT_VALIDATION_CACHE = Path("data/ml_scalper_validation.json")


@dataclass
class ValidationCriteria:
    """Threshold yang harus dipenuhi untuk live mode."""

    # Minimum % fold yang harus positif
    min_positive_folds_pct: float = 0.70
    # Minimum total return
    min_total_return_pct: float = 0.0
    # Maximum drawdown yang diizinkan
    max_drawdown_pct: float = 30.0
    # Minimum jumlah trade untuk statistik meaningful
    min_total_trades: int = 20
    # Minimum Sharpe ratio
    min_sharpe_ratio: float = 0.3
    # Maximum usia validasi (hari) — lewat ini, harus backtest ulang
    max_validation_age_days: float = 14.0


@dataclass
class ValidationCheck:
    """Hasil satu kriteria validasi."""

    name: str
    passed: bool
    value: float
    threshold: float
    unit: str = ""
    description: str = ""

    def __str__(self) -> str:
        icon = "✅" if self.passed else "❌"
        val = f"{self.value:.2f}{self.unit}"
        thr = f"{self.threshold:.2f}{self.unit}"
        op = ">=" if self.passed else "<"
        return f"{icon} {self.name}: {val} {op} {thr} — {self.description}"


@dataclass
class ValidationReport:
    """Laporan lengkap validasi."""

    checks: List[ValidationCheck] = field(default_factory=list)
    passed: bool = False
    validated_at: float = field(default_factory=time.time)
    backtest_summary: str = ""

    def summary(self) -> str:
        """Ringkasan singkat untuk error message."""
        failed = [c.name for c in self.checks if not c.passed]
        if not failed:
            return "All checks passed"
        return f"Failed: {', '.join(failed)}"

    def print_report(self) -> None:
        print("=" * 64)
        print("  ML SCALPER — LIVE MODE VALIDATION REPORT")
        print("=" * 64)
        for check in self.checks:
            print(f"  {check}")
        print()
        if self.passed:
            print("  ✅ VALIDATION PASSED — ML Scalper siap untuk live mode")
        else:
            print("  ❌ VALIDATION FAILED — ML Scalper DIBLOKIR dari live mode")
            failed = [c for c in self.checks if not c.passed]
            print(f"  Kriteria gagal: {len(failed)}/{len(self.checks)}")
            for c in failed:
                print(f"    • {c.name}: {c.description}")
        print("=" * 64)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "validated_at": self.validated_at,
            "backtest_summary": self.backtest_summary,
            "checks": [
                {
                    "name": c.name,
                    "passed": c.passed,
                    "value": c.value,
                    "threshold": c.threshold,
                }
                for c in self.checks
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ValidationReport":
        checks = [
            ValidationCheck(
                name=c["name"],
                passed=c["passed"],
                value=c["value"],
                threshold=c["threshold"],
            )
            for c in data.get("checks", [])
        ]
        return cls(
            checks=checks,
            passed=data.get("passed", False),
            validated_at=data.get("validated_at", 0.0),
            backtest_summary=data.get("backtest_summary", ""),
        )


def check_live_ready(
    result,
    criteria: Optional[ValidationCriteria] = None,
    save_cache: bool = True,
    cache_path: Path = _DEFAULT_VALIDATION_CACHE,
) -> ValidationReport:
    """Validasi hasil backtest ML Scalper untuk live mode.

    Args:
        result: BacktestResult dari src.ml_scalper.backtest.run_backtest()
        criteria: threshold validasi (default: ValidationCriteria())
        save_cache: simpan hasil validasi ke file untuk referensi
        cache_path: path file cache validasi

    Returns:
        ValidationReport dengan passed=True jika semua kriteria terpenuhi
    """
    criteria = criteria or ValidationCriteria()
    report = ValidationReport()

    # ── Check 1: Positive folds percentage ────────────────────────────
    if result.fold_returns:
        positive = sum(1 for r in result.fold_returns if r > 0)
        positive_pct = positive / len(result.fold_returns)
        report.checks.append(ValidationCheck(
            name="positive_folds",
            passed=positive_pct >= criteria.min_positive_folds_pct,
            value=positive_pct * 100,
            threshold=criteria.min_positive_folds_pct * 100,
            unit="%",
            description=(
                f"{positive}/{len(result.fold_returns)} fold positif "
                f"(min {criteria.min_positive_folds_pct:.0%})"
            ),
        ))
    else:
        report.checks.append(ValidationCheck(
            name="positive_folds",
            passed=False,
            value=0.0,
            threshold=criteria.min_positive_folds_pct * 100,
            unit="%",
            description="Tidak ada fold data — backtest belum dijalankan",
        ))

    # ── Check 2: Total return ──────────────────────────────────────────
    report.checks.append(ValidationCheck(
        name="total_return",
        passed=result.total_return_pct > criteria.min_total_return_pct,
        value=result.total_return_pct,
        threshold=criteria.min_total_return_pct,
        unit="%",
        description=f"Return total harus > {criteria.min_total_return_pct:.1f}%",
    ))

    # ── Check 3: Max drawdown ──────────────────────────────────────────
    report.checks.append(ValidationCheck(
        name="max_drawdown",
        passed=result.max_drawdown_pct <= criteria.max_drawdown_pct,
        value=result.max_drawdown_pct,
        threshold=criteria.max_drawdown_pct,
        unit="%",
        description=f"Max drawdown harus <= {criteria.max_drawdown_pct:.1f}%",
    ))

    # ── Check 4: Minimum trades ────────────────────────────────────────
    report.checks.append(ValidationCheck(
        name="min_trades",
        passed=result.total_trades >= criteria.min_total_trades,
        value=float(result.total_trades),
        threshold=float(criteria.min_total_trades),
        unit=" trades",
        description=f"Minimal {criteria.min_total_trades} trade untuk statistik valid",
    ))

    # ── Check 5: Sharpe ratio ──────────────────────────────────────────
    report.checks.append(ValidationCheck(
        name="sharpe_ratio",
        passed=result.sharpe_ratio >= criteria.min_sharpe_ratio,
        value=result.sharpe_ratio,
        threshold=criteria.min_sharpe_ratio,
        unit="",
        description=f"Sharpe ratio harus >= {criteria.min_sharpe_ratio:.1f}",
    ))

    # ── Aggregate ──────────────────────────────────────────────────────
    report.passed = all(c.passed for c in report.checks)
    report.backtest_summary = result.summary() if hasattr(result, "summary") else ""

    # Simpan cache
    if save_cache:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps(report.to_dict(), indent=2), encoding="utf-8"
            )
            logger.info("Validation result disimpan ke: %s", cache_path)
        except Exception as e:
            logger.warning("Gagal simpan validation cache: %s", e)

    return report


def load_cached_validation(
    cache_path: Path = _DEFAULT_VALIDATION_CACHE,
    criteria: Optional[ValidationCriteria] = None,
) -> Optional[ValidationReport]:
    """Load hasil validasi dari cache.

    Return None jika:
    - File tidak ada
    - Validasi sudah expired (lebih dari max_validation_age_days)
    - File rusak
    """
    criteria = criteria or ValidationCriteria()

    if not cache_path.exists():
        return None

    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        report = ValidationReport.from_dict(data)

        # Cek apakah masih fresh
        age_days = (time.time() - report.validated_at) / 86400.0
        if age_days > criteria.max_validation_age_days:
            logger.warning(
                "Validation cache expired (%.1f hari > %.1f hari maks). "
                "Jalankan 'validate' command untuk refresh.",
                age_days,
                criteria.max_validation_age_days,
            )
            return None

        logger.info(
            "Loaded validation cache: passed=%s, age=%.1f hari",
            report.passed,
            age_days,
        )
        return report
    except Exception as e:
        logger.warning("Gagal load validation cache: %s", e)
        return None


def require_live_validation(
    cache_path: Path = _DEFAULT_VALIDATION_CACHE,
    criteria: Optional[ValidationCriteria] = None,
    force: bool = False,
) -> None:
    """Assert bahwa ML Scalper sudah melewati validation untuk live mode.

    Dipanggil di runner.py sebelum masuk live loop.

    Args:
        cache_path: path file cache validasi
        criteria: threshold validasi
        force: bypass validation (dengan log peringatan keras)

    Raises:
        RuntimeError: jika validasi belum dilakukan atau gagal
    """
    if force:
        logger.warning(
            "⚠️  --force-live aktif: MELEWATI VALIDATION GATE. "
            "Ini BERBAHAYA — hanya untuk debugging!"
        )
        return

    report = load_cached_validation(cache_path, criteria)

    if report is None:
        raise RuntimeError(
            "ML Scalper live mode DIBLOKIR: validasi belum dilakukan atau expired.\n"
            "Jalankan dulu: python -m src.ml_scalper_cli validate\n"
            "Atau: python -m src.ml_scalper_cli backtest --days 90"
        )

    if not report.passed:
        raise RuntimeError(
            f"ML Scalper live mode DIBLOKIR: validasi gagal.\n"
            f"Alasan: {report.summary()}\n"
            f"Jalankan lagi: python -m src.ml_scalper_cli validate"
        )

    logger.info(
        "✅ Live mode validation OK — semua %d kriteria terpenuhi",
        len(report.checks),
    )
