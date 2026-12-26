"""Shared Fortitude code.

Everything in here is imported by more than one service, which is the only
reason for a module to live here rather than beside the service that uses it.

What lands here, and when (handover section 4.1):

- ``config.py``, ``logging.py``, ``money.py``, ``timeutil.py``   F2
- ``db.py``, ``audit.py``, ``ids.py``                            F3
- ``contracts.py``, ``market_hours.py``, ``venues/``             F6
- ``model_gateway/``, ``net/safe_fetch.py``                      F10
- ``repos/``, ``testing/``                                       as needed

Two rules this package exists to hold the line on:

- **Exact money.** Rupees are integer paise; USD prices and contract maths are
  ``Decimal``. No module here may use ``float`` for either.
- **The venue adapter seam.** ``venues/`` is the only subpackage that may speak
  to a venue or hold an HTTP or WebSocket client for one, and it speaks to
  public endpoints only: paper trading has no key and signs nothing.
  ``.importlinter`` enforces both halves.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
