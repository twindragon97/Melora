"""Planificador de reaplicacion (M25 P4 ronda 2, B2-a): funcion pura, con un diario construido a mano."""

from __future__ import annotations

import pytest

from melora.platform.security_journal.reapply_plan import (
    ApplyPermissionDiff,
    SetAccountStatus,
    SetRole,
    SubjectRef,
    TransferOwnership,
    plan_security_reapply,
)
from melora.platform.security_journal.reconcile import JournalReconciliationError

ALICE = "aa" * 32
BOB = "bb" * 32
CAROL = "cc" * 32
_REVOCABLE = "downloads.request"


def _line(generation: int, kind: str, payload: dict, subject: str | None = ALICE, version: int = 1) -> dict:
    return {
        "generation": generation,
        "kind": kind,
        "subject_digest": subject,
        "digest_key_version": version if subject is not None else None,
        "payload": payload,
        "at": "2026-11-20T10:00:00+00:00",
    }


def _ref(digest_hex: str, version: int = 1) -> SubjectRef:
    return SubjectRef(bytes.fromhex(digest_hex), version)


def test_cut_ignores_entries_at_or_below_the_counter() -> None:
    journal = [
        _line(2, "user_disabled", {}),
        _line(3, "user_enabled", {}),
        _line(4, "user_disabled", {}),
    ]
    plan = plan_security_reapply(journal, 3)
    assert plan == [SetAccountStatus(_ref(ALICE), "disabled", 4)]


def test_role_changed_takes_to_not_from() -> None:
    plan = plan_security_reapply([_line(5, "role_changed", {"from": "admin", "to": "listener"})], 4)
    assert plan == [SetRole(_ref(ALICE), "listener", 5)]


def test_role_changed_to_owner_fails_closed_without_personal_data() -> None:
    """La via legitima a Owner es `owner_transferred`; esta se salta la atomicidad del traspaso."""
    with pytest.raises(JournalReconciliationError) as error:
        plan_security_reapply([_line(5, "role_changed", {"from": "admin", "to": "owner"})], 0)
    message = str(error.value)
    assert ALICE not in message
    assert "generacion 5" in message
    assert "owner_transferred" in message


def test_two_permission_diffs_of_the_same_subject_give_two_operations_in_order() -> None:
    journal = [
        _line(5, "permissions_changed", {"revoked": [_REVOCABLE], "restored": []}),
        _line(6, "permissions_changed", {"revoked": [], "restored": [_REVOCABLE]}),
    ]
    plan = plan_security_reapply(journal, 4)
    assert plan == [
        ApplyPermissionDiff(_ref(ALICE), frozenset({_REVOCABLE}), frozenset(), 5),
        ApplyPermissionDiff(_ref(ALICE), frozenset(), frozenset({_REVOCABLE}), 6),
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"revoked": ["users.manage"], "restored": []},
        {"revoked": [], "restored": ["owner.transfer"]},
        {"revoked": [_REVOCABLE, "library.read"], "restored": []},
        {"revoked": ["no.existe"], "restored": []},
    ],
)
def test_permissions_changed_outside_the_revocable_set_fails_closed(payload: dict) -> None:
    """Melora solo escribe esta linea tras `check_permission_changes`: lo demas es forjado o corrupto."""
    with pytest.raises(JournalReconciliationError) as error:
        plan_security_reapply([_line(5, "permissions_changed", payload)], 0)
    message = str(error.value)
    assert "generacion 5" in message
    assert ALICE not in message and "aaaaaaaa" not in message.lower()


def test_permissions_changed_message_names_the_permission_but_no_subject() -> None:
    with pytest.raises(JournalReconciliationError) as error:
        plan_security_reapply([_line(5, "permissions_changed", {"revoked": ["users.manage"], "restored": []})], 0)
    message = str(error.value)
    assert "users.manage" in message
    assert ALICE not in message


def test_owner_transferred_is_one_atomic_operation_with_the_outgoing_as_subject() -> None:
    plan = plan_security_reapply([_line(7, "owner_transferred", {"to_digest": BOB}, subject=ALICE, version=2)], 0)
    assert plan == [TransferOwnership(_ref(ALICE, 2), _ref(BOB, 2), 7)]


def test_entries_are_ordered_by_generation_and_other_kinds_are_skipped() -> None:
    journal = [
        _line(9, "user_enabled", {}, subject=CAROL),
        _line(1, "journal_initialized", {}, subject=None),
        _line(8, "user_deleted", {"tombstone": {}}),
        _line(10, "credential_changed", {}),
        _line(11, "tombstones_overridden", {"digests": []}),
    ]
    plan = plan_security_reapply(journal, 0)
    assert plan == [SetAccountStatus(_ref(CAROL), "active", 9)]


def test_unknown_kind_fails_closed_without_personal_data() -> None:
    with pytest.raises(JournalReconciliationError) as error:
        plan_security_reapply([_line(5, "external_account_unlinked", {})], 0)
    assert ALICE not in str(error.value)
    assert "generacion 5" in str(error.value)


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("role_changed", {"from": "admin"}),
        ("role_changed", {"to": "superuser"}),
        ("permissions_changed", {"revoked": "a", "restored": []}),
        ("permissions_changed", {"revoked": [], "restored": [1]}),
        ("permissions_changed", {"revoked": []}),
        ("owner_transferred", {}),
        ("owner_transferred", {"to_digest": "zz" * 32}),
        ("owner_transferred", {"to_digest": "bb" * 31}),
    ],
)
def test_malformed_payload_fails_closed_without_personal_data(kind: str, payload: dict) -> None:
    with pytest.raises(JournalReconciliationError) as error:
        plan_security_reapply([_line(5, kind, payload)], 0)
    message = str(error.value)
    assert ALICE not in message and BOB not in message
    assert "generacion 5" in message


def test_repr_does_not_leak_digests() -> None:
    plan = plan_security_reapply([_line(5, "user_disabled", {})], 0)
    assert ALICE not in repr(plan)
    assert "aaaaaaaa" not in repr(plan).lower()
