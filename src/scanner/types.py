"""Immutable dataclasses for the Scanner pipeline.

This module is part of the *pure* layer: it must not import any I/O library
(``aiohttp``, ``web3``, ``requests``, ``time``), perform any disk access
(``open``), or use unseeded ``random``. It defines the data shapes that flow
through ``Snapshot -> Watchlist`` and supports stable JSON round-trip plus a
canonical content hash, both of which are needed for property-based tests.

All dataclasses are ``frozen=True``. Sequence fields declared as tuples are
coerced from lists in ``__post_init__`` so a JSON parse (which yields lists)
followed by reconstruction produces identical instances. Mapping fields are
wrapped in ``types.MappingProxyType`` so neither callers nor I/O wrappers can
mutate state after construction.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields, is_dataclass
from types import MappingProxyType
from typing import Any, Literal, Mapping

# --- Type aliases -----------------------------------------------------------

Address = str  # lowercase, 0x-prefixed, 42 chars; not enforced at the type level
SafetyProfile = Literal["strict", "moderate", "minimal"]


# --- Internal helpers -------------------------------------------------------


def _freeze_seq(value: Any) -> tuple:
    """Coerce a list/tuple/iterable to a tuple (used by ``__post_init__``)."""
    if isinstance(value, tuple):
        return value
    if isinstance(value, list):
        return tuple(value)
    # Reject sets and other unordered iterables — order matters for determinism.
    if isinstance(value, (set, frozenset)):
        raise TypeError(
            "Scanner dataclass tuple fields must be ordered (list or tuple), "
            f"got {type(value).__name__}"
        )
    return tuple(value)


def _freeze_mapping(value: Any) -> Mapping:
    """Coerce a dict/Mapping to an immutable MappingProxyType wrapper."""
    if isinstance(value, MappingProxyType):
        return value
    if isinstance(value, dict):
        return MappingProxyType(dict(value))
    # Generic Mapping
    return MappingProxyType(dict(value))


def _set(obj: Any, name: str, value: Any) -> None:
    """object.__setattr__ shim (frozen dataclasses block normal assignment)."""
    object.__setattr__(obj, name, value)


# --- Leaf dataclasses -------------------------------------------------------


@dataclass(frozen=True)
class CandlePoint:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume_usd: float


@dataclass(frozen=True)
class SwapEvent:
    """Normalized Uniswap V3 ``Swap`` event.

    ``direction == "buy"`` iff the recipient received the candidate token;
    ``direction == "sell"`` otherwise. ``amount_usd`` is the absolute USD
    notional of the swap valued at its executed price.
    """

    block_ts: int
    log_index: int
    pool_address: Address
    recipient: Address
    direction: Literal["buy", "sell"]
    amount_usd: float


@dataclass(frozen=True)
class TvlPoint:
    ts: int
    liquidity_usd: float


@dataclass(frozen=True)
class SafetyAttributes:
    pool_address: Address
    token_address: Address
    liquidity_usd: float
    pool_age_sec: int
    top_holder_pct: float
    has_open_mint: bool
    lp_locked: bool
    honeypot_probe_passed: bool
    honeypot_probe_skipped: bool
    probe_errors: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _set(self, "probe_errors", _freeze_seq(self.probe_errors))


@dataclass(frozen=True)
class AlertRecord:
    last_alert_ts: int
    last_score: float


# --- Composite dataclasses --------------------------------------------------


@dataclass(frozen=True)
class PoolSnapshot:
    pool_address: Address
    token_address: Address
    token_symbol: str
    token_decimals: int
    fee_tier: int
    liquidity_usd: float

    # Volume window (Req 3)
    recent_volume_usd: float
    baseline_volume_usd: float

    # Breakout window (Req 4)
    bars_1h: tuple[CandlePoint, ...]

    # Liquidity-growth history (Req 5)
    prior_tvl_usd: float | None

    # Buyer-growth + buy/sell imbalance windows (Reqs 6, 7)
    swap_events_recent: tuple[SwapEvent, ...]
    swap_events_prior: tuple[SwapEvent, ...]
    swap_events_unavailable: bool = False

    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _set(self, "bars_1h", tuple(
            b if isinstance(b, CandlePoint) else CandlePoint(**b)
            for b in _freeze_seq(self.bars_1h)
        ))
        _set(self, "swap_events_recent", tuple(
            e if isinstance(e, SwapEvent) else SwapEvent(**e)
            for e in _freeze_seq(self.swap_events_recent)
        ))
        _set(self, "swap_events_prior", tuple(
            e if isinstance(e, SwapEvent) else SwapEvent(**e)
            for e in _freeze_seq(self.swap_events_prior)
        ))
        _set(self, "notes", _freeze_seq(self.notes))


@dataclass(frozen=True)
class ConfigView:
    """Frozen, validated view of all scanner-relevant settings.

    Built once per Scanner process from ``ScannerSettings``; never mutated.
    Shared by the I/O and pure layers. Hashable.
    """

    safety_profile: SafetyProfile
    min_liquidity_usd: float
    min_pool_age_sec: int
    max_top_holder_pct: float
    honeypot_probe_usd: float
    honeypot_max_slippage_pct: float
    known_locker_addresses: tuple[Address, ...]

    weights: Mapping[str, float]
    enabled_signals: tuple[str, ...]

    volume_recent_window_min: int
    volume_spike_floor_ratio: float
    volume_spike_saturation_ratio: float

    breakout_lookback_bars: int
    breakout_min_margin_pct: float
    breakout_saturation_pct: float

    liquidity_growth_window_min: int
    liquidity_growth_floor_pct: float
    liquidity_growth_saturation_pct: float

    buyer_growth_window_min: int
    buyer_growth_floor_count: int
    buyer_growth_saturation_delta: int

    imbalance_window_min: int
    imbalance_floor_ratio: float
    imbalance_saturation_ratio: float

    watchlist_top_n: int
    watchlist_include_rejected: bool

    alert_score_threshold: float
    alert_cooldown_sec: int

    scan_interval_sec: int
    rpc_budget_per_tick: int
    primary_source_timeout_sec: float
    max_universe_size: int

    def __post_init__(self) -> None:
        _set(self, "known_locker_addresses", _freeze_seq(self.known_locker_addresses))
        _set(self, "enabled_signals", _freeze_seq(self.enabled_signals))
        _set(self, "weights", _freeze_mapping(self.weights))


@dataclass(frozen=True)
class CooldownStoreView:
    """Read-only projection of the Cooldown_Store passed into the pure alerter."""

    last_alert_by_token: Mapping[Address, AlertRecord]

    def __post_init__(self) -> None:
        coerced: dict[Address, AlertRecord] = {}
        for addr, rec in dict(self.last_alert_by_token).items():
            if isinstance(rec, AlertRecord):
                coerced[addr] = rec
            elif isinstance(rec, dict):
                coerced[addr] = AlertRecord(**rec)
            else:
                raise TypeError(
                    f"CooldownStoreView entries must be AlertRecord or dict, "
                    f"got {type(rec).__name__}"
                )
        _set(self, "last_alert_by_token", MappingProxyType(coerced))


@dataclass(frozen=True)
class Snapshot:
    """The single input to the pure pipeline.

    Two ``Snapshot`` instances with identical canonical-JSON serializations
    must produce identical ``Watchlist`` outputs; this is the foundation of
    Property 21 (determinism) and Property 23 (JSON round-trip).
    """

    tick_ts: int
    config: ConfigView
    pools: tuple[PoolSnapshot, ...]
    safety_attrs_by_token: Mapping[Address, SafetyAttributes]
    cooldown_view: CooldownStoreView

    def __post_init__(self) -> None:
        _set(self, "pools", tuple(
            p if isinstance(p, PoolSnapshot) else PoolSnapshot(**p)
            for p in _freeze_seq(self.pools)
        ))
        coerced: dict[Address, SafetyAttributes] = {}
        for addr, attrs in dict(self.safety_attrs_by_token).items():
            if isinstance(attrs, SafetyAttributes):
                coerced[addr] = attrs
            elif isinstance(attrs, dict):
                coerced[addr] = SafetyAttributes(**attrs)
            else:
                raise TypeError(
                    f"safety_attrs_by_token entries must be SafetyAttributes "
                    f"or dict, got {type(attrs).__name__}"
                )
        _set(self, "safety_attrs_by_token", MappingProxyType(coerced))

    # ----- canonical JSON -------------------------------------------------

    def to_json(self) -> str:
        """Serialize to canonical JSON.

        ``sort_keys=True`` plus deterministic float repr (Python's built-in
        ``repr(float)`` is round-trip safe per IEEE-754) gives byte-identical
        output for two structurally equal Snapshots.
        """
        return json.dumps(
            _to_jsonable(self),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )

    @classmethod
    def from_json(cls, payload: str) -> "Snapshot":
        """Parse a JSON string previously produced by :meth:`to_json`."""
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("Snapshot JSON must decode to an object")
        return cls(
            tick_ts=int(data["tick_ts"]),
            config=ConfigView(**data["config"]),
            pools=tuple(PoolSnapshot(**p) for p in data["pools"]),
            safety_attrs_by_token={
                addr: SafetyAttributes(**attrs)
                for addr, attrs in data["safety_attrs_by_token"].items()
            },
            cooldown_view=CooldownStoreView(
                last_alert_by_token={
                    addr: AlertRecord(**rec)
                    for addr, rec in data["cooldown_view"][
                        "last_alert_by_token"
                    ].items()
                },
            ),
        )

    def content_hash(self) -> str:
        """Return a SHA-256 hex digest over the canonical JSON of this Snapshot."""
        return hashlib.sha256(self.to_json().encode("ascii")).hexdigest()


# --- Output dataclasses -----------------------------------------------------


@dataclass(frozen=True)
class SubScores:
    volume_spike: float
    price_breakout: float
    liquidity_growth: float
    unique_buyer_growth: float
    buy_sell_imbalance: float
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _set(self, "notes", _freeze_seq(self.notes))


@dataclass(frozen=True)
class SafetyVerdict:
    passed: bool
    failed_filters: tuple[str, ...]

    def __post_init__(self) -> None:
        _set(self, "failed_filters", _freeze_seq(self.failed_filters))


@dataclass(frozen=True)
class WatchlistRow:
    rank: int
    token_address: Address
    token_symbol: str
    pool_address: Address
    liquidity_usd: float
    momentum_score: float
    sub_scores: SubScores
    safety_pass: bool
    safety_reasons: tuple[str, ...]
    tick_ts: int

    def __post_init__(self) -> None:
        _set(self, "safety_reasons", _freeze_seq(self.safety_reasons))
        if isinstance(self.sub_scores, dict):
            _set(self, "sub_scores", SubScores(**self.sub_scores))


@dataclass(frozen=True)
class Watchlist:
    tick_ts: int
    rows: tuple[WatchlistRow, ...]

    def __post_init__(self) -> None:
        _set(self, "rows", tuple(
            r if isinstance(r, WatchlistRow) else WatchlistRow(**r)
            for r in _freeze_seq(self.rows)
        ))


# --- Alert plan dataclasses -------------------------------------------------


@dataclass(frozen=True)
class PendingAlert:
    token_address: Address
    token_symbol: str
    momentum_score: float
    top_three_signals: tuple[tuple[str, float], ...]
    pool_address: Address
    liquidity_usd: float
    new_alert_record: AlertRecord

    def __post_init__(self) -> None:
        _set(self, "top_three_signals", tuple(
            tuple(pair) for pair in _freeze_seq(self.top_three_signals)
        ))
        if isinstance(self.new_alert_record, dict):
            _set(self, "new_alert_record", AlertRecord(**self.new_alert_record))


@dataclass(frozen=True)
class CooldownSkip:
    token_address: Address
    seconds_remaining: int


@dataclass(frozen=True)
class AlertPlan:
    alerts: tuple[PendingAlert, ...]
    cooldown_skips: tuple[CooldownSkip, ...]

    def __post_init__(self) -> None:
        _set(self, "alerts", tuple(
            a if isinstance(a, PendingAlert) else PendingAlert(**a)
            for a in _freeze_seq(self.alerts)
        ))
        _set(self, "cooldown_skips", tuple(
            s if isinstance(s, CooldownSkip) else CooldownSkip(**s)
            for s in _freeze_seq(self.cooldown_skips)
        ))


# --- JSON conversion --------------------------------------------------------


def _to_jsonable(value: Any) -> Any:
    """Recursively convert dataclasses, mappings, and tuples to JSON-safe types.

    ``sort_keys=True`` on ``json.dumps`` handles dict ordering, but we still
    need to walk the object tree so ``MappingProxyType`` and dataclasses
    become plain ``dict``s and tuples become lists.
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        # ``json.dumps`` produces stable repr for finite floats; reject NaN/Inf.
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("Snapshot floats must be finite")
        return value
    if is_dataclass(value):
        return {f.name: _to_jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    raise TypeError(f"Cannot serialize {type(value).__name__} to JSON")


__all__ = [
    "Address",
    "SafetyProfile",
    "CandlePoint",
    "SwapEvent",
    "TvlPoint",
    "SafetyAttributes",
    "AlertRecord",
    "PoolSnapshot",
    "ConfigView",
    "CooldownStoreView",
    "Snapshot",
    "SubScores",
    "SafetyVerdict",
    "WatchlistRow",
    "Watchlist",
    "PendingAlert",
    "CooldownSkip",
    "AlertPlan",
]
