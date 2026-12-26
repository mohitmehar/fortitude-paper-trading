"""The open beta: a new request is let in on the spot, by the system (25 Nov 2026).

Revision ID: 0038
Revises: 0037

The owner wants friends to get in with the link and one shared code, without
approving each of them by hand. ``BETA_AUTO_APPROVE`` (api config, off by
default, and only honoured while the beta passcode is on) does that, and this
revision is the one thing the database has to add for it.

``app.issue_invite`` cannot be reused: it insists on an active admin (the check
is inside the function because SECURITY DEFINER means the caller's own
privileges are not what stops it) and only ``fortitude_admin`` may run it. The
open beta has no admin, and making one up would put a fake person in the audit
trail. So ``app.admit_open_beta`` does what ``issue_invite`` does for a pending
request - approve it, expire any older unused link, insert the new invite -
with ``decided_by`` and ``created_by`` left null, because nobody decided.
The api then redeems that invite with the unchanged ``app.redeem_invite`` in the
same transaction and writes the audit rows on it (``actor = system:open_beta``).

It is narrower than ``issue_invite`` on purpose, and returns null (the request
stays pending, for the admin) for anything an admin should look at:

- only a *pending* request with an email;
- never one whose email already has an account (a trader asking again, an
  admin, a revoked account, or a stranger typing someone else's address), so a
  request never writes into an existing account's trail;
- never one whose mobile number already belongs to somebody else.

It is granted to ``fortitude_app``, the pre-sign-in role, because the request
itself is made as that role. What that grants: the role that can already file a
request can now also have it admitted. The api's flag is the switch; see
docs/adr/0011-open-beta.md for why that is acceptable for the friends beta and
what to do before it is not.
"""

from __future__ import annotations

from db.migrations.sql_loader import run_sql

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("0038_open_beta_admit.up.sql")


def downgrade() -> None:
    run_sql("0038_open_beta_admit.down.sql")
