"""Verify the AUDIT-FIX 2026-06-24 cold-start bootstrap for shallow_buy.

The shallow-buy gate in policy.evaluate() originally required
`state.last_sell_ts is not None`, which prevented cold-start bots from ever
entering via the shallow path. The fix allows shallow_buy on cold start when
`state.last_shallow_buy_ts is None`.

This test inspects the gate expression directly without running the full
evaluate() function (which has many external dependencies).
"""
from __future__ import annotations

import ast
from pathlib import Path


def _find_shallow_gate() -> ast.BoolOp:
    """Parse policy.py and locate the `elif ( cfg.enable_shallow_buy ... )` block."""
    src = Path("src/accumulator_swing/policy.py").read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        # Look for an `elif` whose test is a BoolOp mentioning enable_shallow_buy
        test = node.test
        if not isinstance(test, ast.BoolOp):
            continue
        for v in test.values:
            if (
                isinstance(v, ast.Attribute)
                and v.attr == "enable_shallow_buy"
            ):
                return test
    raise AssertionError("Could not locate shallow-buy `elif` block in policy.py")


def _has_none_compare(node: ast.AST, attr_name: str) -> bool:
    """True iff `node` contains a Compare on `<attr_name> is/is not None`."""
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Compare):
            continue
        left = sub.left
        if not (isinstance(left, ast.Attribute) and left.attr == attr_name):
            continue
        for op, comp in zip(sub.ops, sub.comparators):
            if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comp, ast.Constant) and comp.value is None:
                return True
    return False


def test_shallow_gate_has_cold_start_bootstrap():
    """The shallow-buy condition must allow entry when last_shallow_buy_ts is None."""
    gate = _find_shallow_gate()
    assert _has_none_compare(gate, "last_shallow_buy_ts"), (
        "AUDIT-FIX missing: shallow-buy gate must compare last_shallow_buy_ts "
        "to None for cold-start bootstrap"
    )


def test_shallow_gate_keeps_original_last_sell_ts_check():
    """Original `last_sell_ts is not None` post-distribution branch must remain."""
    gate = _find_shallow_gate()
    flat = ast.dump(gate)
    assert "last_sell_ts" in flat, (
        "Original last_sell_ts check was removed — that was not intended"
    )
