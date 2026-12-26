"""The backtester and the robustness gate.

Perp costs are charged in full - Delta per-product fees, GST, estimated funding
and slippage - because a backtest that omits funding does not slightly
overstate a holding strategy, it reports a different one.

Lands in the lab block (L1, L2).
"""
