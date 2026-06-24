"""Base Token Momentum Scanner package.

Read-only signal-discovery subsystem. The package is split into two layers:

- Pure layer: ``types``, ``config_view``, ``safety``, ``signals``, ``ranker``,
  ``pipeline`` (plus the pure ``decide_alerts`` half of ``alerter``). These
  modules must not perform RPC, HTTP, file I/O, or clock reads, and are
  importable from property tests with synthetic ``Snapshot`` fixtures.
- I/O layer: ``universe``, ``safety_probes``, ``snapshot``, ``cooldown_store``,
  ``watchlist_writer``, ``alerter`` (execute path), ``rpc_budget``,
  ``scheduler``, ``dashboard``, ``runner``. These wrap external systems and
  feed the pure layer.

This file intentionally exposes no symbols; submodules are imported directly
by their callers so the determinism boundary stays explicit.
"""
