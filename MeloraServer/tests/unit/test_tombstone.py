"""El seudónimo y el digest del tombstone (ADR-0006 §13.2), sin base de datos.

Lo que depende de PostgreSQL (`ON CONFLICT`, el disparador, el orden del borrado)
está en `tests/integration/test_user_deletion.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid

from melora.audit.tombstone import compute_subject_digest, generate_pseudonym
from melora.platform.keyring import KeyPurpose, Keyring

# Copia literal del `CHECK` de la migración 0007: si la forma que genera el
# código dejara de cumplirlo, el `INSERT` real fallaría; aquí se ve sin base.
_MIGRATION_PSEUDONYM_FORMAT = re.compile(r"^deleted-user:[0-9A-HJKMNP-TV-Z]{26}$")

_USER_ID = uuid.UUID("12345678-1234-5678-1234-567812345678")


def _keyring(master_key: bytes) -> Keyring:
    return Keyring(active_version=1, keys_by_version={1: master_key})


def test_the_pseudonym_has_the_shape_the_schema_requires() -> None:
    assert _MIGRATION_PSEUDONYM_FORMAT.match(generate_pseudonym())


def test_pseudonyms_are_random_not_repeated() -> None:
    # 128 bits: una repetición en mil muestras sería un generador roto, no mala suerte.
    pseudonyms = {generate_pseudonym() for _ in range(1000)}

    assert len(pseudonyms) == 1000


def test_the_pseudonym_uses_the_full_alphabet_it_may_use() -> None:
    # Un generador que, por ejemplo, solo produjera dígitos pasaría el test de
    # forma y el de unicidad; con 26 caracteres por seudónimo, 200 seudónimos
    # dan 5200 caracteres y el alfabeto de 32 símbolos debe aparecer entero.
    seen = {character for _ in range(200) for character in generate_pseudonym()[-26:]}

    assert len(seen) == 32


def test_the_subject_digest_is_the_hmac_of_the_user_id_under_the_tombstone_key() -> None:
    keyring = _keyring(bytes(range(32)))
    tombstone_key = keyring.derive(KeyPurpose.TOMBSTONE)
    expected = hmac.new(tombstone_key, str(_USER_ID).encode("ascii"), hashlib.sha256).digest()

    assert compute_subject_digest(keyring, _USER_ID) == expected


def test_the_subject_digest_depends_on_the_key_and_on_the_user() -> None:
    keyring = _keyring(bytes(range(32)))
    other_keyring = _keyring(bytes(reversed(range(32))))

    assert compute_subject_digest(keyring, _USER_ID) == compute_subject_digest(keyring, _USER_ID)
    assert compute_subject_digest(keyring, _USER_ID) != compute_subject_digest(other_keyring, _USER_ID)
    assert compute_subject_digest(keyring, _USER_ID) != compute_subject_digest(keyring, uuid.uuid4())


def test_the_subject_digest_is_not_the_one_of_another_purpose() -> None:
    # `k_tombstone` y `k_misc` son subclaves distintas: un digest hecho con la
    # equivocada no casaría con ningún tombstone.
    keyring = _keyring(bytes(range(32)))
    misc_key = keyring.derive(KeyPurpose.MISC)
    with_wrong_purpose = hmac.new(misc_key, str(_USER_ID).encode("ascii"), hashlib.sha256).digest()

    assert compute_subject_digest(keyring, _USER_ID) != with_wrong_purpose
