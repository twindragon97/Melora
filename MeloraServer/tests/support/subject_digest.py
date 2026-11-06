"""Digest del sujeto para las pruebas que insertan en `app_user` (M24a-1a, migración 0055).

El disparador de `app_user` exige `subject_digest` (bytea de 32 bytes) y `digest_key_version`
(int >= 1) en todo INSERT.
"""

from __future__ import annotations

import uuid

from melora.audit.tombstone import compute_subject_digest
from melora.platform.keyring import Keyring

TEST_KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})
TEST_DIGEST_VERSION = 1

# Para INSERT en SQL crudo donde no conviene pasar el digest como parámetro: 32 bytes,
# determinista por id (no choca entre usuarios), con `digest_key_version` = 1.
# `:id::text` NO sirve en `text()` de SQLAlchemy (el `::` anula el parámetro): usar el CAST.
SQL_SUBJECT_DIGEST_FROM_ID_PARAM = "sha256(convert_to(CAST(CAST(:id AS uuid) AS text), 'UTF8'))"
# Para filas con `id` generado en el propio INSERT (`gen_random_uuid()`): digest aleatorio único.
SQL_SUBJECT_DIGEST_RANDOM = "sha256(convert_to(gen_random_uuid()::text, 'UTF8'))"


def test_subject_digest(user_id: uuid.UUID) -> bytes:
    """Mismo digest que el servidor calcula con `TEST_KEYRING` para ese usuario."""
    return compute_subject_digest(TEST_KEYRING, user_id)


# pytest no debe recogerla como prueba por el prefijo `test_`.
test_subject_digest.__test__ = False  # type: ignore[attr-defined]
