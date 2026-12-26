"""The email is the identity; a mobile number that is someone else's is refused (19 Nov 2026).

Revision ID: 0037
Revises: 0036

User testing: a request with a new email and a mobile number that already
belonged to another trader was approved, and ``app.redeem_invite`` attached
it to the *existing* account, because it matched ``email = ... or phone =
...``. The new email never got a login (its passcode was refused), and the
other trader's account had an invite redeemed against it.

Sign-in is by emailed code (CLAUDE.md, ``/access``), and ``users.phone_e164``
is unique, so the email is who a trader is and the phone is contact data that
cannot be shared:

- ``app.request_access`` refuses a number that belongs to another account or
  to another person's pending request, with ``unique_violation`` and a fixed
  message that names nobody; a repeat request is matched by email only.
- ``app.redeem_invite`` finds an existing account by email only, and refuses
  (returns null, so nobody is let in) when the number is held by someone else.

Both are SECURITY DEFINER functions owned by ``fortitude_definer`` (0033), so
they are replaced as that role.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0037_access_email_is_identity.up.sql")


def downgrade() -> None:
    run_sql("0037_access_email_is_identity.down.sql")
