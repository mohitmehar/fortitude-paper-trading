"""One authenticated private WebSocket per verified connection.

Read-only. The login payload is minted by the signer's ``ws_auth_payload`` and
is valid for seconds, so the engine never holds a Delta secret.

Lands in F7.
"""
