"""Las reglas de contenido de las entradas de auditoría, probadas atacándolas.

Cada prueba intenta meter en una entrada de auditoría justo lo que la regla
prohíbe, y exige que el propio tipo lo rechace. Sin base de datos: es dominio
puro (`melora.audit.entry`).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

import pytest

from melora.audit import store
from melora.audit.entry import (
    REASON_MAX_LENGTH,
    ActorKind,
    AuditAction,
    AuditActor,
    AuditEntry,
    AuditOutcome,
    AuditResource,
    AuditResourceType,
    ImportedCheckpointState,
    ChangeSummary,
    InstanceId,
    PersonalField,
    SessionRevokeScope,
    SummaryKey,
)
from melora.identity.permissions import Role

_VERSIONS = Path(__file__).resolve().parents[2] / "src" / "melora" / "migrations" / "versions"

_EMAIL = "persona@example.test"


def _entry(**overrides: object) -> AuditEntry:
    fields: dict[str, object] = {
        "action": AuditAction.USERS_CREATE,
        "outcome": AuditOutcome.SUCCEEDED,
        "actor": AuditActor.system(),
        "change_summary": ChangeSummary.empty(),
    }
    fields.update(overrides)
    return AuditEntry(**fields)  # type: ignore[arg-type]


# -- Reglas 1 y 2: nada personal, y los campos personales solo como hecho ----


def test_a_personal_field_is_recorded_as_a_fact_never_a_value() -> None:
    summary = ChangeSummary.personal_field_changed(PersonalField.EMAIL)

    assert summary.as_json() == {"field": "email", "changed": True}


def test_the_constructor_does_not_accept_a_personal_value_under_any_key() -> None:
    with pytest.raises(TypeError) as excinfo:
        ChangeSummary(facts=((SummaryKey.FIELD, _EMAIL),))

    # El mensaje acaba en los registros: no puede llevar el valor rechazado.
    assert _EMAIL not in str(excinfo.value)


def test_the_constructor_does_not_accept_a_free_key() -> None:
    with pytest.raises(TypeError):
        ChangeSummary(facts=((_EMAIL, True),))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value",
    [_EMAIL, "joel", b"bytes", 1.5, None, uuid.uuid4(), ["lista"], {"clave": "valor"}],
)
def test_only_booleans_integers_instants_and_closed_enums_fit_in_a_summary(value: object) -> None:
    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.FIELD, value),))  # type: ignore[arg-type]


def test_an_enum_outside_the_closed_registry_is_rejected() -> None:
    class Sneaky(Enum):
        EMAIL = "persona@example.test"

    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.FIELD, Sneaky.EMAIL),))


def test_a_naive_instant_is_rejected() -> None:
    with pytest.raises(TypeError):
        ChangeSummary.purge(1, datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=timezone.utc))


def test_journal_imported_normal_path_is_unchanged() -> None:
    summary = ChangeSummary.journal_imported(5, 5, 3, 2, 4)

    assert summary.as_json() == {
        "lines_imported_count": 5,
        "last_generation": 5,
        "mirror_cross_checked_through": 3,
        "lines_beyond_mirror_count": 2,
        "freshness_loss_accepted": True,
        "checkpoint_generation": 4,
    }


def test_journal_imported_new_instance_records_the_expected_facts() -> None:
    mark = datetime(2026, 11, 20, 10, 30, 5, tzinfo=timezone.utc)

    summary = ChangeSummary.journal_imported_new_instance(
        InstanceId("inst-1.a"), mark, 7, 9, ImportedCheckpointState.USABLE, freshness_proven=True
    )

    assert summary.as_json() == {
        "copy_instance_id": "inst-1.a",
        "lines_imported_count": 7,
        "last_generation": 9,
        "checkpoint_state_at_import": ImportedCheckpointState.USABLE.value,
        "freshness_proven": True,
        "backup_mark": mark.isoformat(),
    }


def test_journal_imported_new_instance_without_a_mark_omits_the_fact_instead_of_inventing_one() -> None:
    facts = ChangeSummary.journal_imported_new_instance(
        InstanceId("x"), None, 1, 1, ImportedCheckpointState.ABSENT, freshness_proven=False
    ).as_json()

    assert "backup_mark" not in facts
    assert facts["freshness_proven"] is False


@pytest.mark.parametrize("unsafe", ["../x", "..", ".", "", "a/b", "a\nb", "a\n", "ñ"])
def test_instance_id_rejects_an_unsafe_value(unsafe: str) -> None:
    with pytest.raises(ValueError, match="id de instancia"):
        InstanceId(unsafe)


def test_the_instance_id_error_does_not_carry_the_rejected_value() -> None:
    with pytest.raises(ValueError, match="id de instancia") as raised:
        InstanceId("../secreto-del-operador")

    assert "secreto" not in str(raised.value)


def test_a_bare_string_is_still_rejected_as_a_summary_value() -> None:
    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.COPY_INSTANCE_ID, "inst-1"),))  # type: ignore[arg-type]


@pytest.mark.parametrize("state", list(ImportedCheckpointState))
def test_journal_imported_records_the_checkpoint_state_when_given(state: ImportedCheckpointState) -> None:
    facts = ChangeSummary.journal_imported(5, 5, 3, 2, None, checkpoint_state=state).as_json()

    assert facts["checkpoint_state_at_import"] == state.value


def test_journal_imported_set_aside_records_the_three_facts_and_never_claims_an_attestation() -> None:
    summary = ChangeSummary.journal_imported(
        5, 5, 3, 2, 9, checkpoint_set_aside=True, records_lost=4, checkpoint_reseeded=False
    )

    facts = summary.as_json()
    assert facts["checkpoint_set_aside"] is True
    assert facts["records_lost_floor_count"] == 4
    assert facts["checkpoint_reseeded"] is False
    assert facts["superseded_checkpoint_generation"] == 9
    # Sin esta clave el apunte no se puede leer como «avalado hasta 9».
    assert "checkpoint_generation" not in facts


def test_journal_imported_records_whether_the_checkpoint_left_contradicts_the_journal() -> None:
    facts = ChangeSummary.journal_imported(
        5, 5, 3, 2, 9, checkpoint_set_aside=True, records_lost=4, checkpoint_reseeded=False,
        checkpoint_left_contradicting=True,
    ).as_json()
    benign = ChangeSummary.journal_imported(
        5, 5, 3, 2, 9, checkpoint_set_aside=True, records_lost=4, checkpoint_reseeded=False
    ).as_json()

    assert facts["checkpoint_contradicts_journal"] is True
    assert benign["checkpoint_contradicts_journal"] is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"checkpoint_left_contradicting": True},  # sin apartado
        {"checkpoint_set_aside": True, "records_lost": 4, "checkpoint_left_contradicting": True},  # resembrado
    ],
)
def test_journal_imported_rejects_an_impossible_contradiction(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        ChangeSummary.journal_imported(5, 5, 3, 2, 9, **kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"checkpoint_reseeded": True, "checkpoint_left_contradicting": True},
        {"checkpoint_reseeded": False, "checkpoint_left_contradicting": True},  # contradictorio: el fichero existe
        {"checkpoint_reseeded": True},  # resembrado pero constando ausente
    ],
)
def test_journal_rebuilt_declared_rejects_a_present_checkpoint_recorded_as_absent(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        ChangeSummary.journal_rebuilt(
            5, 5, False, True, 9,
            database_declared_restored=True, records_lost=4, checkpoint_set_aside=True,
            checkpoint_state=ImportedCheckpointState.USABLE, **kwargs,
        )


def test_journal_imported_rejects_loss_facts_without_a_set_aside() -> None:
    with pytest.raises(ValueError):
        ChangeSummary.journal_imported(5, 5, 3, 2, 4, records_lost=1)
    with pytest.raises(ValueError):
        ChangeSummary.journal_imported(5, 5, 3, 2, 4, checkpoint_reseeded=False)


def test_journal_imported_rejects_a_set_aside_without_the_generation_it_set_aside() -> None:
    # Solo se aparta un punto de control USABLE, asi que su generacion existe siempre. Sin este rechazo, el apunte
    # diria «se aparto» sin decir QUE se aparto, y el estado incoherente se podria construir en silencio.
    with pytest.raises(ValueError):
        ChangeSummary.journal_imported(5, 5, 3, 2, None, checkpoint_set_aside=True, records_lost=4)


def test_journal_rebuilt_without_the_declaration_is_unchanged() -> None:
    assert ChangeSummary.journal_rebuilt(7, 7, True, False, 4).as_json() == {
        "lines_rebuilt_count": 7,
        "last_generation": 7,
        "checkpoint_verified": True,
        "checkpoint_absent": False,
        "checkpoint_generation": 4,
    }


def test_journal_rebuilt_declared_records_the_declaration_n_and_the_state() -> None:
    facts = ChangeSummary.journal_rebuilt(
        7, 7, True, False, 7, database_declared_restored=True, checkpoint_state=ImportedCheckpointState.USABLE
    ).as_json()

    assert facts["database_declared_restored"] is True
    assert facts["records_lost_floor_count"] == 0
    assert facts["checkpoint_state_at_import"] == "usable"
    assert facts["checkpoint_generation"] == 7
    assert "checkpoint_set_aside" not in facts


def test_journal_rebuilt_set_aside_never_reads_as_attested_up_to_n() -> None:
    facts = ChangeSummary.journal_rebuilt(
        5,
        5,
        False,
        False,
        10,
        database_declared_restored=True,
        records_lost=5,
        checkpoint_set_aside=True,
        checkpoint_reseeded=False,
        checkpoint_state=ImportedCheckpointState.USABLE,
    ).as_json()

    assert facts["superseded_checkpoint_generation"] == 10
    assert "checkpoint_generation" not in facts  # sin esta clave no se lee como «avalado hasta 10»
    assert facts["checkpoint_verified"] is False
    assert facts["records_lost_floor_count"] == 5
    assert facts["checkpoint_set_aside"] is True and facts["checkpoint_reseeded"] is False
    assert facts["database_declared_restored"] is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"records_lost": 1},
        {"checkpoint_set_aside": True},
        {"checkpoint_reseeded": False},
        {"checkpoint_state": ImportedCheckpointState.ABSENT},
    ],
)
def test_journal_rebuilt_rejects_declaration_facts_without_the_declaration(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        ChangeSummary.journal_rebuilt(7, 7, False, True, None, **kwargs)


@pytest.mark.parametrize(
    ("generation", "verified", "kwargs"),
    [
        (None, False, {}),  # declarada sin estado
        (7, True, {"checkpoint_state": ImportedCheckpointState.USABLE, "records_lost": 3}),  # N sin apartado
        (10, False, {"checkpoint_state": ImportedCheckpointState.USABLE, "checkpoint_set_aside": True}),  # apartado sin N
        (None, False, {"checkpoint_state": ImportedCheckpointState.USABLE, "checkpoint_set_aside": True, "records_lost": 3}),
        (7, True, {"checkpoint_state": ImportedCheckpointState.USABLE, "checkpoint_reseeded": False}),
        (None, False, {"checkpoint_state": ImportedCheckpointState.USABLE}),  # usable sin generacion
        (7, False, {"checkpoint_state": ImportedCheckpointState.ABSENT}),  # generacion sin ser usable
        (10, True, {"checkpoint_state": ImportedCheckpointState.USABLE, "checkpoint_set_aside": True, "records_lost": 3}),
    ],
)
def test_journal_rebuilt_declared_rejects_incoherent_states(generation: int | None, verified: bool, kwargs: dict) -> None:
    with pytest.raises(ValueError):
        ChangeSummary.journal_rebuilt(7, 7, verified, False, generation, database_declared_restored=True, **kwargs)


def test_role_values_and_instance_facts_are_recorded() -> None:
    # Regla 2: "los valores de roles [...] sí se registran".
    summary = ChangeSummary(facts=((SummaryKey.FIELD, Role.ADMIN),))

    assert summary.as_json() == {"field": "admin"}


# -- Regla 3: un usuario, o actor o objetivo, nunca escondido ----------------


def test_no_resource_type_can_stand_for_a_user() -> None:
    assert "user" not in {member.value for member in AuditResourceType}
    assert "users" not in {member.value for member in AuditResourceType}


def test_a_summary_cannot_carry_an_identifier() -> None:
    with pytest.raises(TypeError):
        ChangeSummary(facts=((SummaryKey.AFFECTED_USER_COUNT, uuid.uuid4()),))  # type: ignore[arg-type]


def test_an_action_on_many_users_records_how_many_not_who() -> None:
    assert ChangeSummary.affected_users(3).as_json() == {"affected_user_count": 3}


def test_failed_jobs_retried_summary_is_exactly_two_counts() -> None:
    detail = ChangeSummary.failed_jobs_retried(4, 2).as_json()

    assert detail == {"jobs": 4, "requesters": 2}
    assert set(detail) == {"jobs", "requesters"}
    assert all(type(value) is int for value in detail.values())
    with pytest.raises(TypeError):
        ChangeSummary.failed_jobs_retried(uuid.uuid4(), 2)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ChangeSummary.failed_jobs_retried(4, "2")  # type: ignore[arg-type]


def test_job_priority_actions_have_exact_values() -> None:
    assert AuditAction.DOWNLOADS_JOB_PRIORITISED.value == "downloads.job.prioritised"
    assert AuditAction.DOWNLOADS_JOB_PRIORITY_REMOVED.value == "downloads.job.priority_removed"
    assert AuditResourceType.ACQUISITION_JOB.value == "acquisition_job"


@pytest.mark.parametrize(
    "action", [AuditAction.DOWNLOADS_JOB_PRIORITISED, AuditAction.DOWNLOADS_JOB_PRIORITY_REMOVED]
)
def test_job_priority_entry_builds_without_target_user(action: AuditAction) -> None:
    job_id = uuid.uuid4()

    entry = _entry(
        action=action,
        resource=AuditResource(AuditResourceType.ACQUISITION_JOB, job_id),
        change_summary=ChangeSummary.empty(),
    )

    assert entry.target_user is None
    assert entry.resource.type is AuditResourceType.ACQUISITION_JOB
    assert entry.change_summary.as_json() == {}


def test_a_system_actor_carries_no_user_identity() -> None:
    with pytest.raises(ValueError):
        AuditActor(kind=ActorKind.SYSTEM, user_id=uuid.uuid4())


def test_a_user_actor_needs_an_identity() -> None:
    with pytest.raises(ValueError):
        AuditActor(kind=ActorKind.USER)


# -- Regla 4: reason acotado -------------------------------------------------


def test_reason_at_the_limit_is_accepted_and_one_more_is_not() -> None:
    _entry(reason="x" * REASON_MAX_LENGTH)
    with pytest.raises(ValueError):
        _entry(reason="x" * (REASON_MAX_LENGTH + 1))


def test_a_blank_reason_is_rejected() -> None:
    with pytest.raises(ValueError):
        _entry(reason="   ")


def test_reason_limit_matches_the_migration() -> None:
    source = (_VERSIONS / "0007_audit.py").read_text(encoding="utf-8")
    declared = re.search(r"^_REASON_MAX_LENGTH = (\d+)$", source, re.MULTILINE)

    assert declared is not None
    assert int(declared.group(1)) == REASON_MAX_LENGTH


# -- Lo que el escritor no manda, y los nombres que no pueden cambiar ---------


def test_the_insert_does_not_send_what_the_database_stamps() -> None:
    sql = str(store._INSERT_ENTRY_SQL)

    for column in ("occurred_at", "retention_days_at_insert", "pseudonym", "reason_redacted"):
        assert column not in sql


def test_audit_action_identifiers_are_stable() -> None:
    # Renombrar uno rompe la lectura de todo el rastro anterior.
    assert {action.value for action in AuditAction} == {
        "audit.started",
        "audit.retention.purged",
        "auth.session.revoked",
        "downloads.queue.paused",
        "downloads.queue.resumed",
        "downloads.failed_jobs.retried",
        "downloads.job.prioritised",
        "downloads.job.priority_removed",
        "downloads.settings.max_parallel_jobs.changed",
        "catalog.duplicate.dismissed",
        "catalog.duplicate.undismissed",
        "catalog.track.merged",
        "catalog.track.merge_undone",
        "catalog.artist.merged",
        "catalog.artist.merge_undone",
        "catalog.album_import.created",
        "catalog.album_import.refresh_skipped",
        "catalog.album_import.refreshed",
        "catalog.loved_sync.created",
        "catalog.loved_sync.reused",
        "catalog.mix_candidate.created",
        "catalog.mix_candidate.reused",
        "catalog.search_result.confirmed",
        "catalog.search_result.reused",
        "invitations.create",
        "invitations.redeem",
        "invitations.revoke",
        "journal.imported_from_backup",
        "journal.imported_new_instance",
        "journal.rebuilt_from_mirror",
        "lastfm.data_purged",
        "lastfm.link_failed",
        "lastfm.linked",
        "lastfm.purge_notice.dismissed",
        "lastfm.unlinked",
        "matching.identity.asserted",
        "matching.resolution.chosen",
        "owner.break_glass",
        "personalization.radio_on_demand.created",
        "restore.reconciled",
        "backup.manual.requested",
        "backup.restore_notice.dismissed",
        "restore.tombstones_overridden",
        "security.refresh_reuse_detected",
        "settings.audit_retention.changed",
        "toolchain.ytdlp.update",
        "users.create",
        "owner.transfer",
        "users.credential_reset.issued",
        "users.credential_reset.redeemed",
        "users.credential_reset.revoked",
        "users.delete",
        "users.disable",
        "users.email.changed",
        "users.enable",
        "users.password.changed",
        "users.permissions.change",
        "users.profile.changed",
        "users.role.change",
    }


def test_the_migration_and_the_code_agree_on_the_started_action() -> None:
    source = (_VERSIONS / "0008_audit_purge.py").read_text(encoding="utf-8")
    declared = re.search(r'^_STARTED_ACTION = "([^"]+)"$', source, re.MULTILINE)

    assert declared is not None
    assert declared.group(1) == AuditAction.AUDIT_STARTED.value


def test_session_scopes_are_the_ones_the_http_contract_names() -> None:
    assert {scope.value for scope in SessionRevokeScope} == {"one", "others", "all"}
