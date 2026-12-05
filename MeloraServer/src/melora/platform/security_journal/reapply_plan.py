"""Planificador de la reaplicacion de cambios de seguridad tras restaurar (M25 P4 ronda 2, pieza B2-a).

Funcion PURA: lee lineas ya parseadas del diario y devuelve que reaplicar y en que orden. No toca la base, no
necesita el llavero y no decide que sujetos estan borrados (el aplicador los omite: ya tiene los `user_id`).

Regla unica para todos los tipos que planifica, los `*_KIND` de este modulo (enmienda a ADR-0039 §6): se aplican, EN ORDEN DE GENERACION, las entradas con
`generation > journal_generation` de la base restaurada. No vale «gana la mas reciente por sujeto»: un
`permissions_changed` es una DIFERENCIA (`revoked`, `restored`), asi que una sola entrada no determina el estado.
Sigue siendo idempotente porque cada operacion es de conjuntos.

La forma del `payload` de cada tipo la fija el escritor del diario y la lee `_operations_for` de este modulo, no la prosa
de ADR-0039: leer ahi, no aqui. Dos rarezas que el codigo no deja a la vista: `permissions_changed` es una
DIFERENCIA, y en `owner_transferred` el sujeto de la linea es el Owner SALIENTE.

Los mensajes de error llevan la generacion y el motivo, nunca digests ni seudonimos.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from melora.platform.security_journal.reconcile import JournalReconciliationError

USER_DISABLED_KIND = "user_disabled"
USER_ENABLED_KIND = "user_enabled"
ROLE_CHANGED_KIND = "role_changed"
PERMISSIONS_CHANGED_KIND = "permissions_changed"
OWNER_TRANSFERRED_KIND = "owner_transferred"
EXTERNAL_ACCOUNT_UNLINKED_KIND = "external_account_unlinked"

CREDENTIAL_CHANGED_KIND = "credential_changed"

#: Tipos que el planificador ignora a proposito. `user_deleted` lo reaplican los pasos 3 a 5.
_NOT_THIS_PIECE_KINDS = frozenset({"journal_initialized", "tombstones_overridden", "user_deleted"})

# Proveedores externos con vinculo por usuario. Hoy solo Last.fm (`lastfm_link`); un proveedor nuevo exige decidir aqui
# y en `reconciliation_reapply` que tabla se vacia, asi que un nombre desconocido falla cerrado.
_KNOWN_EXTERNAL_PROVIDERS = frozenset({"lastfm"})

# Valores de `identity.permissions.Role`; se repiten aqui porque `platform` no importa de `identity`.
_VALID_ROLES = frozenset({"owner", "admin", "listener"})
# Valores de cadena de `identity.permissions.REVOCABLE_PERMISSIONS`; se repiten aqui por la misma razon.
# `tests/architecture/test_security_journal_reapply_classification.py` comprueba que no se desincronicen.
_REVOCABLE_PERMISSION_NAMES = frozenset({"downloads.request"})
# Valores de cadena de `identity.permissions.Permission`; se repiten aqui por la misma razon. Es la PERTENENCIA al
# catalogo lo que decide si un nombre de la linea se puede nombrar en un error: la forma no distingue un permiso de un
# nombre propio. `tests/architecture/test_security_journal_reapply_classification.py` comprueba que no se desincronicen.
_CATALOGUED_PERMISSION_NAMES = frozenset(
    {
        "library.read",
        "library.manage.own",
        "playlists.manage.own",
        "playback.use",
        "profile.manage.own",
        "downloads.request",
        "downloads.manage.own",
        "downloads.queue.read",
        "downloads.queue.manage",
        "downloads.settings.manage",
        "catalog.correct",
        "media.delete",
        "users.read",
        "users.manage",
        "users.delete",
        "users.roles.assign",
        "users.roles.assign.admin",
        "invitations.manage",
        "server.settings.read",
        "server.settings.manage",
        "server.status.read",
        "providers.credentials.manage",
        "server.maintenance.run",
        "audit.read",
        "owner.transfer",
        "server.restore.notice.dismiss",
    }
)
_DIGEST_HEX = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class SubjectRef:
    """Un digest solo no significa nada: va siempre con la version de clave con la que se calculo."""

    subject_digest: bytes = field(repr=False)
    digest_key_version: int


@dataclass(frozen=True, slots=True)
class SetAccountStatus:
    subject: SubjectRef
    status: str  # "disabled" | "active"
    generation: int


@dataclass(frozen=True, slots=True)
class SetRole:
    subject: SubjectRef
    role: str
    generation: int


@dataclass(frozen=True, slots=True)
class ApplyPermissionDiff:
    subject: SubjectRef
    revoke: frozenset[str] = field(repr=False)
    restore: frozenset[str] = field(repr=False)
    generation: int


@dataclass(frozen=True, slots=True)
class TransferOwnership:
    """Un traspaso de propiedad es UNA operacion: el aplicador lo resuelve y lo aplica entero o no lo aplica.

    Media transferencia es peor que ninguna (deja cero Owner), asi que la atomicidad es estructural: no hay dos
    operaciones que puedan resolverse por separado. `subject` es el saliente (el de la linea); la version de clave del
    entrante no esta en la linea y la resolucion prueba todas las del llavero.
    """

    subject: SubjectRef
    incoming: SubjectRef
    generation: int


@dataclass(frozen=True, slots=True)
class UnlinkExternalAccount:
    """Fail safe (ADR-0012): la copia es anterior a la desvinculacion y trae la credencial otra vez; se elimina."""

    subject: SubjectRef
    provider: str
    generation: int


@dataclass(frozen=True, slots=True)
class MarkCredentialMustChange:
    """Fail safe: la copia trae el hash ANTERIOR al cambio y el diario no lleva el hash (D-88), asi que no se puede
    restaurar el nuevo; lo unico seguro es marcar al sujeto para que sustituya la contrasena que ha vuelto."""

    subject: SubjectRef
    generation: int


ReapplyOperation = (
    SetAccountStatus | SetRole | ApplyPermissionDiff | TransferOwnership | UnlinkExternalAccount | MarkCredentialMustChange
)


def plan_security_reapply(
    journal_fields: Sequence[Mapping[str, Any]], journal_generation: int
) -> list[ReapplyOperation]:
    """Operaciones a reaplicar, en orden de generacion (y, dentro de una linea, en el orden en que importan)."""
    operations: list[ReapplyOperation] = []
    for fields in sorted(journal_fields, key=lambda line: line["generation"]):
        generation = fields["generation"]
        if generation <= journal_generation:
            continue
        kind = fields["kind"]
        if kind in _NOT_THIS_PIECE_KINDS:
            continue
        operations.extend(_operations_for(kind, fields, generation))
    return operations


def _operations_for(kind: str, fields: Mapping[str, Any], generation: int) -> list[ReapplyOperation]:
    where = f"registro {kind} de la generacion {generation}"
    subject = _subject_of(fields, where)
    payload = fields.get("payload")
    if not isinstance(payload, dict):
        raise JournalReconciliationError(f"{where}: el payload no es un objeto")
    if kind == USER_DISABLED_KIND:
        return [SetAccountStatus(subject, "disabled", generation)]
    if kind == USER_ENABLED_KIND:
        return [SetAccountStatus(subject, "active", generation)]
    if kind == ROLE_CHANGED_KIND:
        role = _role(payload, "to", where)
        # La unica via legitima a Owner es `owner_transferred`, que respeta degradar->promover y es atomica. Un
        # `role_changed` hacia owner seria una via alternativa que se salta esa atomicidad y puede chocar con
        # `ux_app_user_single_owner`; se rechaza en vez de interpretarla.
        if role == "owner":
            raise JournalReconciliationError(
                f"{where}: un cambio de rol hacia owner solo es valido como owner_transferred"
            )
        return [SetRole(subject, role, generation)]
    if kind == PERMISSIONS_CHANGED_KIND:
        revoke = _string_set(payload, "revoked", where)
        restore = _string_set(payload, "restored", where)
        # Propiedad de la LINEA, no del estado resultante: Melora solo escribe esta linea tras
        # `check_permission_changes`, asi que lo que no sea subconjunto de REVOCABLE_PERMISSIONS no lo escribio ella
        # (a ningun usuario). Un nombre desconocido tampoco esta en el conjunto, y falla igual.
        # El nombre viene de la LINEA, que puede estar forjada: `JournalReconciliationError` se relanza tal cual
        # (`_SANITIZED_ERRORS`, backup/reconciliation_run.py) prometiendo que no lleva datos controlados por el
        # atacante. Por eso solo se nombra lo que PERTENECE al catalogo (`_CATALOGUED_PERMISSION_NAMES`); lo demas se
        # cuenta, nunca se copia. Nunca el sujeto.
        offending = (revoke | restore) - _REVOCABLE_PERMISSION_NAMES
        if offending:
            nameable = sorted(offending & _CATALOGUED_PERMISSION_NAMES)
            unrecognized = len(offending) - len(nameable)
            detail = []
            if nameable:
                detail.append(", ".join(nameable))
            if unrecognized:
                detail.append(f"{unrecognized} nombre(s) no reconocido(s)")
            raise JournalReconciliationError(
                f"{where}: permiso no retirable en el diario ({'; '.join(detail)}); linea forjada o corrupta"
            )
        return [ApplyPermissionDiff(subject, revoke, restore, generation)]
    if kind == OWNER_TRANSFERRED_KIND:
        return _owner_transfer(subject, payload, where, generation)
    if kind == EXTERNAL_ACCOUNT_UNLINKED_KIND:
        provider = payload.get("provider")
        # El nombre viene de la LINEA: si no es un proveedor conocido no se copia al mensaje.
        if not isinstance(provider, str) or provider not in _KNOWN_EXTERNAL_PROVIDERS:
            raise JournalReconciliationError(f"{where}: `provider` ausente o no es un proveedor conocido")
        return [UnlinkExternalAccount(subject, provider, generation)]
    if kind == CREDENTIAL_CHANGED_KIND:
        # El payload (`via`, etc.) no decide nada y no se lee: la operacion es la misma sea cual sea la via.
        return [MarkCredentialMustChange(subject, generation)]
    raise JournalReconciliationError(f"{where}: tipo sin reaplicacion definida")


def _owner_transfer(
    outgoing: SubjectRef, payload: dict[str, Any], where: str, generation: int
) -> list[ReapplyOperation]:
    to_digest = payload.get("to_digest")
    if not isinstance(to_digest, str) or not _DIGEST_HEX.fullmatch(to_digest):
        raise JournalReconciliationError(f"{where}: to_digest ausente o no es hexadecimal de 32 bytes")
    # La linea no trae la version del destino. `owner_transfer.py` lee `subject_digest` del destino sin su
    # `digest_key_version`; se asume la del sujeto de la linea (la activa en ese momento).
    incoming = SubjectRef(bytes.fromhex(to_digest), outgoing.digest_key_version)
    return [TransferOwnership(outgoing, incoming, generation)]


def _subject_of(fields: Mapping[str, Any], where: str) -> SubjectRef:
    digest_hex = fields.get("subject_digest")
    version = fields.get("digest_key_version")
    if not isinstance(digest_hex, str) or not _DIGEST_HEX.fullmatch(digest_hex):
        raise JournalReconciliationError(f"{where}: subject_digest ausente o mal formado")
    if isinstance(version, bool) or not isinstance(version, int):
        raise JournalReconciliationError(f"{where}: digest_key_version no es un entero")
    return SubjectRef(bytes.fromhex(digest_hex), version)


def _role(payload: dict[str, Any], key: str, where: str) -> str:
    role = payload.get(key)
    if not isinstance(role, str) or role not in _VALID_ROLES:
        raise JournalReconciliationError(f"{where}: `{key}` ausente o no es un rol conocido")
    return role


def _string_set(payload: dict[str, Any], key: str, where: str) -> frozenset[str]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise JournalReconciliationError(f"{where}: `{key}` no es una lista de cadenas")
    return frozenset(value)
