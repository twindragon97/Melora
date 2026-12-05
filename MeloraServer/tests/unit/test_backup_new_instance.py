"""Decision de instancia nueva: caso feliz, un motivo por prueba y combinaciones."""

from __future__ import annotations

import pytest

from melora.backup.new_instance import (
    DestinationJournalState,
    FreshnessEvidence,
    NotNewInstanceReason,
    judge_new_instance,
)
from melora.platform.security_journal.checkpoint import CheckpointReading, CheckpointState, UnverifiableReason

COPY_ID = "11111111-1111-1111-1111-111111111111"
DEST_ID = "22222222-2222-2222-2222-222222222222"
MARK = "20261201T030000Z"

USABLE = CheckpointReading(CheckpointState.USABLE, generation=5, sha256="a" * 64)
ABSENT = CheckpointReading(CheckpointState.ABSENT)
OTHER = CheckpointReading(CheckpointState.UNVERIFIABLE, reason=UnverifiableReason.OTHER_INSTANCE)


def _unverifiable(reason: UnverifiableReason) -> CheckpointReading:
    return CheckpointReading(CheckpointState.UNVERIFIABLE, reason=reason)


def _fresh_records(instance_id: str = DEST_ID) -> list[dict[str, object]]:
    return [{"kind": "journal_initialized", "instance_id": instance_id, "generation": 1}]


def _judge(**overrides):
    arguments = {
        "copy_instance_id": COPY_ID,
        "copy_mark": MARK,
        "destination_state": DestinationJournalState(journal_generation=1, instance_id=DEST_ID),
        "destination_journal_records": _fresh_records(),
        "sibling_backup_names": [MARK],
        "copy_instance_checkpoint": OTHER,
    }
    arguments.update(overrides)
    return judge_new_instance(**arguments)


def test_the_measured_first_boot_is_a_new_instance() -> None:
    verdict = _judge()
    assert verdict.is_new_instance
    assert verdict.reasons == ()
    assert verdict.newer_backup_marks == ()
    assert verdict.freshness is FreshnessEvidence.NOT_PROVEN


def test_missing_table_and_missing_journal_is_a_new_instance() -> None:
    assert _judge(destination_state=None, destination_journal_records=None).is_new_instance


def test_generation_above_one_is_history() -> None:
    state = DestinationJournalState(journal_generation=2, instance_id=DEST_ID)
    verdict = _judge(destination_state=state)
    assert verdict.reasons == (NotNewInstanceReason.JOURNAL_GENERATION_ABOVE_ONE,)
    assert not verdict.is_new_instance


def test_generation_zero_still_counts_as_new() -> None:
    state = DestinationJournalState(journal_generation=0, instance_id=DEST_ID)
    assert _judge(destination_state=state, destination_journal_records=None).is_new_instance


def test_same_instance_id_is_not_new() -> None:
    state = DestinationJournalState(journal_generation=1, instance_id=COPY_ID)
    verdict = _judge(destination_state=state, destination_journal_records=_fresh_records(COPY_ID))
    assert verdict.reasons == (NotNewInstanceReason.SAME_INSTANCE_ID,)


@pytest.mark.parametrize(
    "records",
    [
        [],
        _fresh_records() + _fresh_records(),
        _fresh_records() + [{"kind": "user_deleted", "instance_id": DEST_ID}],
        [{"kind": "user_deleted", "instance_id": DEST_ID}],
        _fresh_records(COPY_ID),
        [{"kind": "journal_initialized"}],
    ],
)
def test_a_journal_that_is_not_one_own_initialization_is_history(records) -> None:
    verdict = _judge(destination_journal_records=records)
    assert verdict.reasons == (NotNewInstanceReason.JOURNAL_HAS_HISTORY,)


def test_a_journal_without_destination_state_is_history() -> None:
    verdict = _judge(destination_state=None)
    assert verdict.reasons == (NotNewInstanceReason.JOURNAL_HAS_HISTORY,)


def test_a_newer_complete_backup_is_named() -> None:
    verdict = _judge(sibling_backup_names=[MARK, "20261203T030000Z", "20261202T030000Z"])
    assert verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    assert verdict.newer_backup_marks == ("20261202T030000Z", "20261203T030000Z")


def test_unrelated_and_double_suffix_names_do_not_count() -> None:
    names = [
        MARK,
        "20261204T030000Z.tmp",
        "20261204T030000Z.partial.partial",
        "20261204T030000Z.partial.purging",
        "20261204T030000Z.purging.purging",
        "notas",
    ]
    assert _judge(sibling_backup_names=names).is_new_instance


def test_a_newer_purging_backup_proves_the_origin_stayed_alive() -> None:
    verdict = _judge(sibling_backup_names=[MARK, "20261204T030000Z.purging"])
    assert verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    assert verdict.newer_backup_marks == ("20261204T030000Z.purging",)


def test_an_older_purging_backup_does_not_count() -> None:
    assert _judge(sibling_backup_names=[MARK, "20261101T030000Z.purging"]).is_new_instance


def test_a_newer_partial_backup_proves_the_origin_stayed_alive() -> None:
    verdict = _judge(sibling_backup_names=[MARK, "20261203T030000Z.partial"])
    assert verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    assert verdict.newer_backup_marks == ("20261203T030000Z.partial",)


def test_an_older_partial_backup_does_not_count() -> None:
    assert _judge(sibling_backup_names=[MARK, "20261101T030000Z.partial"]).is_new_instance


def test_a_short_form_mark_neither_counts_as_a_backup_nor_hides_a_real_one() -> None:
    verdict = _judge(
        copy_mark="20261001T030000Z",
        sibling_backup_names=["20261001T030000Z", "20261015T030000Z", "2026101T030000Z"],
    )
    assert verdict.reasons == (NotNewInstanceReason.NEWER_BACKUP_EXISTS,)
    assert verdict.newer_backup_marks == ("20261015T030000Z",)


def test_marks_are_compared_as_instants_not_as_text() -> None:
    assert "2026101T030000Z" > "20261015T030000Z"  # el orden de texto se equivoca; el cronologico no
    assert _judge(copy_mark="20261015T030000Z", sibling_backup_names=["2026101T030000Z"]).is_new_instance


def test_a_copy_mark_that_is_not_canonical_cannot_be_judged() -> None:
    with pytest.raises(ValueError, match="no es una marca de copia canonica"):
        _judge(copy_mark="2026101T030000Z")


def test_equal_or_older_marks_do_not_count() -> None:
    assert _judge(sibling_backup_names=[MARK, "20261130T030000Z", "20240101T000000Z"]).is_new_instance


def test_a_usable_checkpoint_of_the_copy_attests_freshness() -> None:
    verdict = _judge(copy_instance_checkpoint=USABLE)
    assert verdict.is_new_instance
    assert verdict.freshness is FreshnessEvidence.ATTESTED


def test_an_absent_checkpoint_proceeds_without_proof() -> None:
    verdict = _judge(copy_instance_checkpoint=ABSENT)
    assert verdict.is_new_instance
    assert verdict.freshness is FreshnessEvidence.NOT_PROVEN


@pytest.mark.parametrize(
    "reason",
    [UnverifiableReason.UNREADABLE, UnverifiableReason.INVALID_MAC, UnverifiableReason.UNKNOWN_KEY_VERSION],
)
def test_an_unverifiable_checkpoint_of_the_copy_is_not_new(reason) -> None:
    verdict = _judge(copy_instance_checkpoint=_unverifiable(reason))
    assert verdict.reasons == (NotNewInstanceReason.COPY_CHECKPOINT_UNVERIFIABLE,)


def test_every_failing_check_is_reported() -> None:
    state = DestinationJournalState(journal_generation=3, instance_id=COPY_ID)
    verdict = _judge(
        destination_state=state,
        destination_journal_records=[],
        sibling_backup_names=[MARK, "20261203T030000Z"],
        copy_instance_checkpoint=_unverifiable(UnverifiableReason.INVALID_MAC),
    )
    assert set(verdict.reasons) == set(NotNewInstanceReason)
    assert verdict.newer_backup_marks == ("20261203T030000Z",)
