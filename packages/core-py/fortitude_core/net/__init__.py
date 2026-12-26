"""Outbound HTTP we do not fully control.

``safe_fetch`` is the only way a user-supplied URL is ever fetched (R4c): it
resolves DNS first and refuses private, loopback, link-local, CGNAT and
metadata addresses, re-checks every redirect hop, and caps size and time.

Lands in F10.
"""
