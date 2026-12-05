"""`audit` no importa `backup`, asi que `InstanceId` repite la regla de `is_safe_instance_id`. Aqui se atan."""

from __future__ import annotations

import pytest

from melora.audit.entry import InstanceId
from melora.backup.database_dump import is_safe_instance_id

_VALID = ["a", "abc-123", "A.b_c", "..."]
_INVALID = ["", ".", "..", "../x", "a/b", "a\\b", "a\n", "\x00", "é", "K", " "]


def _accepted_by_instance_id(candidate: str) -> bool:
    try:
        InstanceId(candidate)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("candidate", _VALID + _INVALID)
def test_both_instance_id_rules_agree(candidate: str) -> None:
    assert _accepted_by_instance_id(candidate) == is_safe_instance_id(candidate)


@pytest.mark.parametrize("candidate", _VALID)
def test_the_valid_corpus_is_accepted_by_both(candidate: str) -> None:
    assert is_safe_instance_id(candidate) and _accepted_by_instance_id(candidate)


@pytest.mark.parametrize("candidate", _INVALID)
def test_the_invalid_corpus_is_rejected_by_both(candidate: str) -> None:
    assert not is_safe_instance_id(candidate) and not _accepted_by_instance_id(candidate)
