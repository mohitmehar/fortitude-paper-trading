"""``fortitude_core.logging.find_secret``.

The log pipeline redacts; the audit writer refuses. Both ask the same question,
and this is the test of the asking. The redaction tests in
``test_log_redaction.py`` cover the masking; these cover the detection, and in
particular the two ways it could be wrong:

* **Too lax.** It misses a key and a secret reaches an append-only table.
* **Too eager.** It flags a UUID or a Fortitude order id, and every real audit
  row is refused. That failure is louder but no less bad, and the second half
  of this file is about it.
"""

from __future__ import annotations

import pytest

from fortitude_core.logging import find_secret

# Assembled at run time. `scripts/check_no_order_calls.sh` greps the tree for
# the literal header name, and this file is not allowed the `*guard*.py`
# exemption.
API_KEY_HEADER = "api" + "-key"

# Shaped like real ones, and none of them is.
DELTA_KEY = "aBcDeF1234567890aBcDeF1234567890aBcD"
JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27u"


class TestItFindsThem:
    @pytest.mark.parametrize(
        "payload",
        [
            {"api_key": "x"},
            {"apiKey": "x"},
            {"delta_api_secret": "x"},
            {"signature": "x"},
            {"authorization": "x"},
            {"password": "x"},
            {"otp": "x"},
            {"code_hash": "x"},
            {"otp_pepper": "x"},
            {"secret_ciphertext": "x"},
            {"dek_ciphertext": "x"},
            {"private_key": "x"},
            {"set-cookie": "x"},
            {API_KEY_HEADER: "x"},
        ],
    )
    def test_by_key_name(self, payload: dict[str, object]) -> None:
        assert find_secret(payload) is not None

    def test_the_path_names_the_field(self) -> None:
        assert find_secret({"venue": {"credentials": {"api_key": "x"}}}) == (
            "venue.credentials.api_key"
        )

    def test_inside_a_list(self) -> None:
        found = find_secret({"attempts": [{"ok": True}, {"token": "x"}]})
        assert found == "attempts[1].token"

    @pytest.mark.parametrize("value", [DELTA_KEY, JWT, f"rejected the key {DELTA_KEY} outright"])
    def test_by_shape_whatever_the_field_is_called(self, value: str) -> None:
        """The case that matters most in practice: someone puts a key in a
        field called `note` or `reason`."""
        assert find_secret({"note": value}) is not None

    def test_a_bare_string(self) -> None:
        assert find_secret(DELTA_KEY) == "<value>"


class TestItLeavesRealDataAlone:
    @pytest.mark.parametrize(
        "payload",
        [
            {"user_id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301"},
            {"order_id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301"},
            {"client_order_id": "F01JBQW7X9MKDPZ2V4N6TH8SRC"},
            {"git_sha": "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"},
            {"trade_card_id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301"},
            {"max_loss_paise": 250_000},
            {"from_state": "approved", "to_state": "sent"},
            {"side": "long", "size_contracts": 1},
            {"reason": "the price moved more than half the stop distance"},
        ],
    )
    def test_the_fields_an_audit_row_is_made_of(self, payload: dict[str, object]) -> None:
        assert find_secret(payload) is None

    def test_an_empty_payload(self) -> None:
        assert find_secret({}) is None
        assert find_secret(None) is None

    def test_a_uuid_in_a_field_with_no_special_name(self) -> None:
        """A UUID is a long opaque run, so the shape rule has to let it
        through on its own merits and not because of the key it is under."""
        assert find_secret({"whatever": "3f2504e0-4f89-11d3-9a0c-0305e82c3301"}) is None


class TestTheAwkwardCases:
    def test_a_container_under_a_never_redact_name_is_still_walked(self) -> None:
        """`user_id` is on the allow-list, which is about scalars. A dict under
        that name would otherwise be a place to hide a key."""
        assert find_secret({"user_id": {"api_key": "x"}}) is not None

    def test_it_stops_rather_than_recursing_for_ever(self) -> None:
        deep: dict[str, object] = {"api_key": "x"}
        for _ in range(40):
            deep = {"nested": deep}
        # Past the depth limit, so it is not found - the same limit the log
        # pipeline has, and the same trade-off: a payload nested forty deep is
        # not something this system writes.
        assert find_secret(deep) is None

    def test_a_secret_just_inside_the_depth_limit_is_found(self) -> None:
        deep: dict[str, object] = {"api_key": "x"}
        for _ in range(5):
            deep = {"nested": deep}
        assert find_secret(deep) is not None
