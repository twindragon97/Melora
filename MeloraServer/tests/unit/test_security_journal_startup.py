"""M24a-1a S5: senal S4, `journal_initialized`, checkpoint con MAC y vaciado periodico (sin base de datos)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.exc import DBAPIError

from melora.platform.keyring import Keyring
from melora.platform.security_journal import startup, writer
from melora.platform.security_journal import checkpoint as checkpoint_module
from melora.platform.security_journal.format import GENESIS_PREV, build_line
from melora.platform.security_journal.startup import (
    JournalStartupRefused,
    MirrorState,
    initialize_journal,
    run_periodic_flush,
    verify_journal_against_mirror,
)

INSTANCE = UUID("11111111-1111-1111-1111-111111111111")
OTHER_INSTANCE = UUID("22222222-2222-2222-2222-222222222222")
KEYRING = Keyring(active_version=1, keys_by_version={1: bytes(range(32))})


#: Diario simulado de los ayudantes: cada checkpoint plantado registra el sha de su generacion, de modo que
#: la comprobacion de `write_checkpoint` ve un fichero que concuerda. Las pruebas del guard llaman a
#: `checkpoint_module.write_checkpoint` con su propio `sha256_at_generation`.
_PLANTED_LINES: dict[int, str] = {}


#: La lectura real, capturada antes de que el fixture autouse la sustituya.
_REAL_READ_MIRROR_WINDOW = startup._read_mirror_window


def _patch_window(monkeypatch: pytest.MonkeyPatch, rows_reader: object = None, ceiling: int | None = None) -> None:
    """Sustituye la lectura acotada (`_read_mirror_window`): techo `ceiling` y las filas de `rows_reader(engine,
    after, until)` (ninguna si es `None`)."""

    async def window(engine: object, after: int, until: int) -> startup.MirrorWindow:
        rows = [] if rows_reader is None else await rows_reader(engine, after, until)  # type: ignore[operator]
        return startup.MirrorWindow(ceiling, rows)

    monkeypatch.setattr(startup, "_read_mirror_window", window)


@pytest.fixture(autouse=True)
def _no_appended_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    """Por defecto el espejo no da nada por anexado ni filas: los motores de estas pruebas son `object()`."""
    _patch_window(monkeypatch)


class _StubReader(writer.LockedLineReader):
    """El `LockedLineReader` de `flush` sin descriptor: las lineas salen de `shas`. Lo unico que exige el callback."""

    def __init__(self, tail: writer._FileTail, shas: dict[int, str]) -> None:
        super().__init__(-1, tail)
        self._shas = shas

    def hashes(self, first: int, last: int) -> dict[int, str | None]:
        return {generation: self._shas.get(generation) for generation in range(first, last + 1)}


def write_checkpoint(
    path: Path, keyring: Keyring, generation: int, sha256: str, instance_id: str = str(INSTANCE)
) -> None:
    _PLANTED_LINES[generation] = sha256
    checkpoint_module.write_checkpoint(
        path, keyring, generation, sha256, instance_id, sha256_at_generation=_PLANTED_LINES.get, contrasted_after=0
    )


def checkpoint_mac(
    keyring: Keyring, generation: int, sha256: str, key_version: int, instance_id: str = str(INSTANCE)
) -> str:
    return checkpoint_module.checkpoint_mac(keyring, generation, sha256, key_version, instance_id)


def _write_journal(path: Path, instance_id: UUID) -> None:
    from datetime import UTC, datetime

    line, _ = build_line(
        kind="journal_initialized",
        instance_id=instance_id,
        generation=1,
        at=datetime(2026, 11, 6, tzinfo=UTC),
        subject_digest=None,
        digest_key_version=None,
        payload={},
        prev=GENESIS_PREV,
    )
    path.write_bytes((line + "\n").encode("utf-8"))


def _state(generation: int = 1, max_journaled: int | None = 1) -> MirrorState:
    return MirrorState(str(INSTANCE), generation, max_journaled)


def _write_journal_up_to(path: Path, last_generation: int) -> None:
    """Un diario valido de la instancia con las generaciones 1..last_generation encadenadas."""
    from datetime import UTC, datetime

    lines: list[str] = []
    previous = GENESIS_PREV
    for generation in range(1, last_generation + 1):
        line, previous = build_line(
            kind="journal_initialized",
            instance_id=INSTANCE,
            generation=generation,
            at=datetime(2026, 11, 6, tzinfo=UTC),
            subject_digest=None,
            digest_key_version=None,
            payload={},
            prev=previous,
        )
        lines.append(line + "\n")
    path.write_bytes("".join(lines).encode("utf-8"))


# --- Senal S4 -----------------------------------------------------------------------------------------------


def test_s4_acepta_el_diario_de_la_instancia(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, INSTANCE)
    verify_journal_against_mirror(_state(), journal)


def test_s4_se_niega_si_el_fichero_falta(tmp_path: Path) -> None:
    with pytest.raises(JournalStartupRefused):
        verify_journal_against_mirror(_state(), tmp_path / "journal.jsonl")


def test_s4_se_niega_si_el_fichero_es_ilegible(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    journal.write_bytes(b"esto no es un diario\n")
    with pytest.raises(JournalStartupRefused):
        verify_journal_against_mirror(_state(), journal)


def test_s4_se_niega_si_el_instance_id_es_otro(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, OTHER_INSTANCE)
    with pytest.raises(JournalStartupRefused):
        verify_journal_against_mirror(_state(), journal)


def test_el_fichero_por_delante_del_espejo_no_es_s4_lo_detecta_la_compuerta_como_s2(tmp_path: Path) -> None:
    """Base restaurada de una copia anterior: es S2 (ADR-0010 §3.3.3), no S4. La verificacion NO lo rechaza;
    la compuerta (`restore_gate`, `mirror_generation < journal_last_generation`) lo ve y dispara la reconciliacion."""
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, INSTANCE)  # termina en la generacion 1
    verify_journal_against_mirror(_state(generation=0, max_journaled=None), journal)


def test_s2_con_el_espejo_atrasado_pero_sin_perdida_no_lo_tapa_la_comprobacion_simetrica(tmp_path: Path) -> None:
    """P4: la nueva comprobacion (`max_anexado > ultima_del_fichero`) no puede tapar a la compuerta de
    restauracion (`contador < ultima_del_fichero`). Juntas darian `contador < ultima < max_anexado <= contador`,
    imposible: `stage()` (`writer.py`) inserta la fila y sube el contador en la misma transaccion, asi que toda
    fila tiene `generation <= contador`. Son excluyentes; el escenario S2 sigue pasando por esta fase."""
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 5)
    verify_journal_against_mirror(_state(generation=3, max_journaled=3), journal)


def test_s4_instancia_del_owner_con_todo_en_45_no_se_niega(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 45)
    verify_journal_against_mirror(_state(generation=45, max_journaled=45), journal)


# --- Checkpoint en el arranque (M25 P5 pieza 3) ---------------------------------------------------------------


def _line_sha(journal: Path, generation: int) -> str:
    return json.loads(journal.read_text("utf-8").splitlines()[generation - 1])["sha256"]


def _verify_with_checkpoint(tmp_path: Path, journal_generations: int, checkpoint_generation: int, sha256: str | None):
    """Diario valido hasta `journal_generations` y checkpoint firmado; ejecuta la validacion del arranque."""
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, journal_generations)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, checkpoint_generation, sha256 or _line_sha(journal, checkpoint_generation))
    state = _state(generation=journal_generations, max_journaled=journal_generations)
    startup._verify_file(state, journal, KEYRING, checkpoint)
    return journal


def test_checkpoint_del_owner_45_y_45_con_el_mismo_sha_arranca(tmp_path: Path) -> None:
    _verify_with_checkpoint(tmp_path, 45, 45, None)


def test_checkpoint_por_delante_de_la_cola_se_niega_con_su_mensaje(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 3)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 5, "a" * 64)
    with pytest.raises(JournalStartupRefused, match="le falta la cola") as raised:
        startup._verify_file(_state(3, 3), journal, KEYRING, checkpoint)
    message = str(raised.value)
    assert "atestigua hasta la generacion 5" in message
    assert "solo sirve si existe uno mas nuevo" in message
    assert "melora journal import-from-backup <directorio de la copia>" in message
    assert "--accept-journal-loss" in message and "resucitaran" in message
    assert "pendiente" not in message
    assert "Reponga" not in message


def test_el_mensaje_de_cola_truncada_con_el_fichero_perdido_dice_que_la_orden_sirve_tal_cual(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 5, "a" * 64)
    with pytest.raises(JournalStartupRefused, match="le falta la cola") as raised:
        startup._verify_file(_state(0, None), journal, KEYRING, checkpoint)
    message = str(raised.value)
    assert "melora journal import-from-backup <directorio de la copia>" in message
    assert "sirve tal cual" in message
    assert "NEGARA" not in message


def test_el_mensaje_de_cola_truncada_con_el_fichero_corto_dice_que_hay_que_apartar_el_diario(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 3)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 5, "a" * 64)
    with pytest.raises(JournalStartupRefused, match="le falta la cola") as raised:
        startup._verify_file(_state(3, 3), journal, KEYRING, checkpoint)
    message = str(raised.value)
    assert "melora journal import-from-backup <directorio de la copia>" in message
    assert "se NEGARA" in message
    assert "APARTAR el diario truncado, sin borrarlo" in message
    assert "sirve tal cual" not in message


def test_checkpoint_por_detras_con_el_sha_de_esa_generacion_arranca(tmp_path: Path) -> None:
    _verify_with_checkpoint(tmp_path, 10, 4, None)


def test_checkpoint_por_detras_con_otro_sha_se_niega_porque_el_contenido_se_reescribio(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 10)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 4, "b" * 64)
    with pytest.raises(JournalStartupRefused, match="se reescribio"):
        startup._verify_file(_state(10, 10), journal, KEYRING, checkpoint)


def test_checkpoint_por_detras_con_cadena_rota_se_niega(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 5)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 2, _line_sha(journal, 2))
    lines = journal.read_text("utf-8").splitlines()
    lines[0] = lines[0].replace("journal_initialized", "journal_initializee")  # la cola sigue leyendose
    journal.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))  # bytes: write_text traduciria a CRLF en Windows
    # Con la linea 1 alterada la cola (solo se parsea la ultima) pasa S4; la negativa llega al validar la cadena.
    with pytest.raises(JournalStartupRefused, match="no se puede leer o su cadena no es valida"):
        startup._verify_file(_state(5, 5), journal, KEYRING, checkpoint)


def test_checkpoint_ausente_arranca_y_se_registra(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 3)
    with caplog.at_level("ERROR"):
        startup._verify_file(_state(3, 3), journal, KEYRING, tmp_path / "journal.checkpoint")
    assert "state=absent" in caplog.text
    assert "el espejo llega a la generacion 3" in caplog.text


def test_checkpoint_ausente_con_espejo_sin_anexar_se_registra_como_arranque_nuevo(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 1)
    with caplog.at_level("ERROR"):
        startup._verify_file(_state(1, None), journal, KEYRING, tmp_path / "journal.checkpoint")
    assert "arranque nuevo" in caplog.text


def test_checkpoint_inverificable_arranca_y_se_registra_con_su_razon(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 3)
    checkpoint = tmp_path / "journal.checkpoint"
    checkpoint.write_bytes(b"no es json")
    with caplog.at_level("ERROR"):
        startup._verify_file(_state(3, 3), journal, KEYRING, checkpoint)
    assert "state=unverifiable reason=unreadable" in caplog.text


def test_s4_se_niega_si_el_espejo_anexo_mas_de_lo_que_tiene_el_fichero(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 4)
    with pytest.raises(JournalStartupRefused, match="le faltan lineas") as raised:
        verify_journal_against_mirror(_state(generation=5, max_journaled=5), journal)
    assert "Reponga el fichero" in str(raised.value)
    assert str(INSTANCE) not in str(raised.value)


def test_s4_fichero_ausente_con_espejo_ya_anexado_sigue_negandose_con_el_mensaje_de_antes(tmp_path: Path) -> None:
    with pytest.raises(JournalStartupRefused, match="Falta el diario"):
        verify_journal_against_mirror(_state(generation=3, max_journaled=3), tmp_path / "journal.jsonl")


def test_s4_tolera_fichero_ausente_si_nunca_se_anexo_nada(tmp_path: Path) -> None:
    verify_journal_against_mirror(_state(generation=1, max_journaled=None), tmp_path / "journal.jsonl")


# --- Rango (G, cola] contra el espejo (M25, ADR-0044 §7.8) ------------------------------------------------------

_DIGEST_OF_ATTACKER = b"\xab" * 32


def _row(generation: int, at_day: int = 6, digest: bytes | None = None, kind: str = "journal_initialized"):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    return SimpleNamespace(
        generation=generation, kind=kind, subject_digest=digest,
        digest_key_version=None if digest is None else 1, payload={},
        at=datetime(2026, 11, at_day, tzinfo=UTC),
    )


def _write_chain(path: Path, rows: list) -> None:
    """Diario encadenado con exactamente el contenido de `rows` (las del atacante recalculan la cadena)."""
    lines: list[str] = []
    previous = GENESIS_PREV
    for row in rows:
        line, previous = build_line(
            kind=row.kind, instance_id=INSTANCE, generation=row.generation, at=row.at,
            subject_digest=row.subject_digest, digest_key_version=row.digest_key_version,
            payload=row.payload, prev=previous,
        )
        lines.append(line + "\n")
    path.write_bytes("".join(lines).encode("utf-8"))


def _check_window(
    monkeypatch: pytest.MonkeyPatch, journal: Path, rows: list, after: int, until: int
) -> None:
    """La comprobacion compartida con las filas dadas y el lector de fichero del arranque."""

    async def fake_rows(_engine, _after, _until):
        return rows

    _patch_window(monkeypatch, fake_rows)
    asyncio.run(
        startup.verify_window_against_mirror(
            None, str(INSTANCE), after, until,  # type: ignore[arg-type]
            lambda first, last: writer.read_journal_line_hashes(journal, first, last),
        )
    )


def test_ventana_linea_reescrita_con_cadena_recalculada_se_niega_sin_datos_de_usuario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[4] = _row(5, digest=_DIGEST_OF_ATTACKER, kind="owner_transferred")  # la reescribe el atacante y recalcula desde G
    journal = tmp_path / "journal.jsonl"
    _write_chain(journal, forged)
    with pytest.raises(startup.JournalWindowMismatch, match="entre la generacion 4 y la 6") as raised:
        _check_window(monkeypatch, journal, truth[3:], 3, 6)
    assert _DIGEST_OF_ATTACKER.hex() not in str(raised.value)
    assert str(INSTANCE) not in str(raised.value)


def test_ventana_con_retraso_legitimo_del_checkpoint_arranca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]
    journal = tmp_path / "journal.jsonl"
    _write_chain(journal, truth)
    _check_window(monkeypatch, journal, truth[3:], 3, 6)


def test_ventana_una_fila_pendiente_en_el_rango_se_omite_porque_la_consulta_no_la_trae(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La consulta solo trae filas anexadas: una pendiente (aunque su contenido difiera) no entra en la comparacion."""
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[4] = _row(5, at_day=9)  # el fichero difiere de una fila que seguiria pendiente
    journal = tmp_path / "journal.jsonl"
    _write_chain(journal, forged)
    appended_only = [row for row in truth[3:] if row.generation != 5]
    _check_window(monkeypatch, journal, appended_only, 3, 6)  # la 6 se reconstruye sobre el sha de la 5 del fichero



def test_ventana_tras_restauracion_las_generaciones_sin_fila_se_omiten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Base restaurada con contador 3 y fichero hasta 6: no hay filas por encima del 3, y la compuerta se evalua."""
    journal = tmp_path / "journal.jsonl"
    _write_journal_up_to(journal, 6)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 3, _line_sha(journal, 3))
    window = startup._verify_file(_state(3, 3), journal, KEYRING, checkpoint)
    assert window == (3, 6)
    _check_window(monkeypatch, journal, [], 3, 6)


def test_ventana_la_consulta_solo_pide_filas_anexadas_dentro_del_rango() -> None:
    sql = str(startup._READ_JOURNALED_WINDOW_SQL)
    assert "journaled_at IS NOT NULL" in sql
    assert "generation > :after" in sql and "generation <= :until" in sql


def test_ventana_vacia_en_el_caso_normal_no_lee_ni_filas_ni_fichero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_dir = tmp_path
    journal = writer.journal_path(journal_dir)
    _write_journal_up_to(journal, 5)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 5, _line_sha(journal, 5))
    calls: list[str] = []

    async def fake_mirror(_engine):
        return _state(5, 5)

    async def fake_rows(*_args):
        calls.append("rows")
        return []

    def fake_fields(*_args):
        calls.append("fields")
        raise AssertionError("no debe leerse el fichero entero")

    # El contraste del rango lee por `read_journal_line_hashes` (y, por debajo, `_iter_capped_lines`), no por
    # `read_journal_fields`: el centinela vigila los lectores que de verdad se usan.
    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    _patch_window(monkeypatch, fake_rows)
    monkeypatch.setattr(startup, "read_journal_fields", fake_fields)
    monkeypatch.setattr(startup, "read_journal_line_hashes", fake_fields)
    monkeypatch.setattr(writer, "_iter_capped_lines", fake_fields)
    asyncio.run(startup.verify_journal(None, journal_dir, KEYRING, checkpoint))  # type: ignore[arg-type]
    assert calls == []


def test_ventana_no_vacia_pide_las_filas_del_rango_y_las_contrasta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[5] = _row(6, at_day=9)
    journal = writer.journal_path(tmp_path)
    _write_chain(journal, forged)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 3, _line_sha(journal, 3))
    asked: list[tuple[int, int]] = []

    async def fake_mirror(_engine):
        return _state(6, 6)

    async def fake_rows(_engine, after, until):
        asked.append((after, until))
        return truth[after:until]

    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    _patch_window(monkeypatch, fake_rows)
    with pytest.raises(JournalStartupRefused, match="no coincide con la fila del espejo de la generacion 6"):
        asyncio.run(startup.verify_journal(None, tmp_path, KEYRING, checkpoint))  # type: ignore[arg-type]
    assert asked == [(3, 6)]


@pytest.mark.parametrize("checkpoint_state", ["absent", "unreadable"])
def test_arranque_sin_checkpoint_usable_con_el_espejo_contradiciendo_el_fichero_se_niega(
    checkpoint_state: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: misma lista que el avance y la copia. Sin checkpoint usable el arranque contrasta (0, cola]: una cadena
    reescrita y recalculada tras borrar o corromper el checkpoint ya no arranca."""
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[5] = _row(6, at_day=9)
    journal = writer.journal_path(tmp_path)
    _write_chain(journal, forged)
    checkpoint = tmp_path / "journal.checkpoint"
    if checkpoint_state == "unreadable":
        checkpoint.write_bytes(b"no es json")
    asked: list[tuple[int, int]] = []

    async def fake_mirror(_engine):
        return _state(6, 6)

    async def fake_rows(_engine, after, until):
        asked.append((after, until))
        return truth[after:until]

    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    _patch_window(monkeypatch, fake_rows)
    with pytest.raises(JournalStartupRefused, match="no coincide con la fila del espejo de la generacion 6"):
        asyncio.run(startup.verify_journal(None, tmp_path, KEYRING, checkpoint))  # type: ignore[arg-type]
    assert asked == [(0, 6)]


def test_arranque_sin_checkpoint_sobre_instancia_nueva_o_base_restaurada_arranca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin falso positivo: las generaciones sin fila se omiten. Base restaurada (contador 3, fichero hasta 6, filas
    solo hasta 3) y diario sin fichero (instancia nueva) arrancan sin checkpoint. Lo pone rojo una comprobacion
    DEMASIADO estricta (exigir una fila por generacion)."""
    truth = [_row(g) for g in range(1, 7)]
    journal = writer.journal_path(tmp_path)
    _write_chain(journal, truth)
    checkpoint = tmp_path / "journal.checkpoint"
    mirror_rows = truth[:3]

    async def fake_mirror(_engine):
        return _state(3, 3)

    async def fake_rows(_engine, after, until):
        return [row for row in mirror_rows if after < row.generation <= until]

    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    _patch_window(monkeypatch, fake_rows)
    asyncio.run(startup.verify_journal(None, tmp_path, KEYRING, checkpoint))  # type: ignore[arg-type]

    new_instance = tmp_path / "nueva"
    new_instance.mkdir()

    async def new_mirror(_engine):
        return _state(0, None)

    monkeypatch.setattr(startup, "read_mirror_state", new_mirror)
    asyncio.run(startup.verify_journal(None, new_instance, KEYRING, new_instance / "journal.checkpoint"))  # type: ignore[arg-type]


def test_el_testigo_del_vaciado_solo_acepta_el_lector_bajo_cerrojo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3: un callable cualquiera ya no firma sin testigo en silencio: el callback falla."""
    target = tmp_path / "journal.checkpoint"
    tail = writer._FileTail(5, "55" * 32, str(INSTANCE))

    async def fake_flush(engine: object, journal_file: Path, on_appended: object) -> int:
        await on_appended(tail, {5: "55" * 32}.get)  # type: ignore[operator]
        return 0

    monkeypatch.setattr(startup, "flush", fake_flush)
    with pytest.raises(TypeError, match="LockedLineReader"):
        asyncio.run(startup.flush_and_checkpoint(object(), tmp_path / "j", KEYRING, target))  # type: ignore[arg-type]
    assert not target.exists()


@pytest.mark.parametrize(
    "database_failure",
    [
        DBAPIError("SELECT 1", None, Exception("canceling statement due to statement timeout")),
        TimeoutError(),
    ],
    ids=["server_statement_timeout", "client_timeout"],
)
def test_un_fallo_de_la_base_al_arrancar_no_manda_a_reponer_el_fichero(
    database_failure: Exception, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3: el vencimiento del servidor (`DBAPIError`, no `OSError`) y el del cliente (`TimeoutError`, que SI es
    `OSError`) culpan a la base, no al fichero: el operador no debe reponer un diario que esta bien."""
    truth = [_row(g) for g in range(1, 7)]
    journal = writer.journal_path(tmp_path)
    _write_chain(journal, truth)
    checkpoint = tmp_path / "journal.checkpoint"
    write_checkpoint(checkpoint, KEYRING, 3, _line_sha(journal, 3))

    async def fake_mirror(_engine):
        return _state(6, 6)

    async def failing_rows(_engine, _after, _until):
        raise database_failure

    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    _patch_window(monkeypatch, failing_rows)
    with pytest.raises(JournalStartupRefused, match="contra la base de datos") as refused:
        asyncio.run(startup.verify_journal(None, tmp_path, KEYRING, checkpoint))  # type: ignore[arg-type]
    assert "Reponga el fichero" not in str(refused.value)
    assert refused.value.__cause__ is database_failure


def _verify_window_with_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cap: int
) -> list[tuple[int, int]]:
    """Diario de 6 lineas sin checkpoint (ventana (0, 6]) con el tope puesto en `cap`; devuelve las ventanas pedidas."""
    truth = [_row(g) for g in range(1, 7)]
    _write_chain(writer.journal_path(tmp_path), truth)
    asked: list[tuple[int, int]] = []

    async def fake_mirror(_engine):
        return _state(6, 6)

    async def fake_rows(_engine, after, until):
        asked.append((after, until))
        return [row for row in truth if after < row.generation <= until]

    monkeypatch.setattr(startup, "read_mirror_state", fake_mirror)
    monkeypatch.setattr(startup, "MAX_ATTESTED_WINDOW_LINES", cap)
    _patch_window(monkeypatch, fake_rows)
    asyncio.run(startup.verify_journal(None, tmp_path, KEYRING, tmp_path / "journal.checkpoint"))  # type: ignore[arg-type]
    return asked


def test_arranque_con_la_ventana_por_encima_del_tope_arranca_y_lo_registra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """El fallo seria determinista (cada arranque, mismo diario): se registra y se arranca, sin contrastar y sin el
    mensaje de "la base no responde", que mandaria a reintentar algo que no va a cambiar."""
    with caplog.at_level("ERROR"):
        asked = _verify_window_with_cap(tmp_path, monkeypatch, cap=5)
    assert asked == []
    assert "security_journal.startup_window_too_large (6 lines > 5)" in caplog.text
    assert "contra la base de datos" not in caplog.text
    assert "compruebe que la base" not in caplog.text


def test_arranque_con_la_ventana_en_el_tope_se_contrasta_como_siempre(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("ERROR"):
        asked = _verify_window_with_cap(tmp_path, monkeypatch, cap=6)
    assert asked == [(0, 6)]
    assert "startup_window_too_large" not in caplog.text


def test_s4_lee_la_cola_bajo_el_bloqueo_del_diario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """H2: con el bloqueo retenido por otro (p. ej. el break-glass anexando), S4 no lee: espera y se niega."""
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, INSTANCE)
    monkeypatch.setattr(writer, "LOCK_TIMEOUT_SECONDS", 0.2)
    holder = os.open(journal, os.O_RDWR | getattr(os, "O_BINARY", 0))
    lock = writer._ExclusiveFileLock(holder)
    lock.acquire()
    try:
        with pytest.raises(JournalStartupRefused):
            verify_journal_against_mirror(_state(), journal)
    finally:
        lock.release()
        os.close(holder)
    verify_journal_against_mirror(_state(), journal)  # suelto el bloqueo, lee


def test_con_la_bandera_de_cancelacion_el_sondeo_termina_enseguida(tmp_path: Path) -> None:
    """N3: un hilo de `to_thread` ya no sondea (ni toca el descriptor) tras `cancel`, aunque quede tiempo."""
    journal = tmp_path / "journal.jsonl"
    journal.write_bytes(b"")
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0)
    holder, waiter = os.open(journal, flags), os.open(journal, flags)
    writer._ExclusiveFileLock(holder).acquire()
    try:
        lock = writer._ExclusiveFileLock(waiter)
        lock.cancel()
        started = time.monotonic()
        with pytest.raises(writer.JournalLockTimeout):
            lock.acquire(timeout_seconds=30)
        assert time.monotonic() - started < 1
    finally:
        os.close(waiter)
        os.close(holder)


def test_la_espera_del_bloqueo_tiene_limite_y_error_tipado(tmp_path: Path) -> None:
    """L5: un bloqueo retenido por otro descriptor agota el limite con `JournalLockTimeout`, sin colgarse."""
    journal = tmp_path / "journal.jsonl"
    journal.write_bytes(b"")
    flags = os.O_RDWR | getattr(os, "O_BINARY", 0)
    holder, waiter = os.open(journal, flags), os.open(journal, flags)
    held = writer._ExclusiveFileLock(holder)
    held.acquire()
    try:
        started = time.monotonic()
        with pytest.raises(writer.JournalLockTimeout):
            writer._ExclusiveFileLock(waiter).acquire(0.2)
        assert time.monotonic() - started < 5
        held.release()
        writer._ExclusiveFileLock(waiter).acquire(0.2)  # liberado, se obtiene
    finally:
        os.close(waiter)
        os.close(holder)


def test_s4_el_error_no_lleva_el_instance_id(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    _write_journal(journal, OTHER_INSTANCE)
    with pytest.raises(JournalStartupRefused) as raised:
        verify_journal_against_mirror(_state(), journal)
    assert str(OTHER_INSTANCE) not in str(raised.value)
    assert str(INSTANCE) not in str(raised.value)


# --- journal_initialized ------------------------------------------------------------------------------------


class _Result:
    def __init__(self, value: int) -> None:
        self._value = value

    def scalar_one(self) -> int:
        return self._value


class _Transaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> None:
        return None


class _FakeConnection:
    def __init__(self, engine: "_FakeEngine") -> None:
        self._engine = engine

    async def execute(self, statement: object) -> _Result:
        return _Result(self._engine.generation)

    def begin(self) -> _Transaction:
        return _Transaction()

    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _FakeEngine:
    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.staged: list[tuple[str, dict, object]] = []

    def connect(self) -> _FakeConnection:
        return _FakeConnection(self)


@pytest.fixture
def staged(monkeypatch: pytest.MonkeyPatch) -> _FakeEngine:
    engine = _FakeEngine(generation=0)

    async def fake_stage(connection: _FakeConnection, kind: str, payload: dict, user_id: object = None) -> int:
        engine.staged.append((kind, payload, user_id))
        engine.generation += 1
        return engine.generation

    monkeypatch.setattr(startup, "stage", fake_stage)
    return engine


def test_journal_initialized_se_escribe_una_vez_y_no_se_repite(staged: _FakeEngine) -> None:
    assert asyncio.run(initialize_journal(staged)) is True
    assert asyncio.run(initialize_journal(staged)) is False
    assert staged.staged == [("journal_initialized", {}, None)]


def test_journal_initialized_no_se_escribe_si_ya_hay_generacion() -> None:
    engine = _FakeEngine(generation=3)
    assert asyncio.run(initialize_journal(engine)) is False
    assert engine.staged == []


# --- Checkpoint ---------------------------------------------------------------------------------------------


def test_checkpoint_se_escribe_completo_y_sin_temporales(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 7, "ab" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["last_generation"] == 7
    assert content["last_sha256"] == "ab" * 32
    assert content["mac"] == checkpoint_mac(KEYRING, 7, "ab" * 32, KEYRING.active_version)
    assert [entry.name for entry in tmp_path.iterdir()] == ["journal.checkpoint"]


def test_checkpoint_reemplaza_el_anterior(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 1, "aa" * 32)
    write_checkpoint(target, KEYRING, 2, "bb" * 32)
    assert json.loads(target.read_text(encoding="utf-8"))["last_generation"] == 2


def test_checkpoint_no_retrocede_con_escrituras_en_orden_inverso(tmp_path: Path) -> None:
    """H2: llega primero la generacion 5 y despues la 3 (otro proceso, orden inverso): se queda la 5."""
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 5, "55" * 32)
    write_checkpoint(target, KEYRING, 3, "33" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["last_generation"] == 5
    assert content["last_sha256"] == "55" * 32
    assert content["mac"] == checkpoint_mac(KEYRING, 5, "55" * 32, KEYRING.active_version)
    assert [entry.name for entry in tmp_path.iterdir()] == ["journal.checkpoint"]


def test_checkpoint_ilegible_se_reemplaza(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    target.write_bytes(b"basura")
    write_checkpoint(target, KEYRING, 1, "aa" * 32)
    assert json.loads(target.read_text(encoding="utf-8"))["last_generation"] == 1


def test_checkpoint_un_fallo_no_deja_el_destino_a_medias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 1, "aa" * 32)
    before = target.read_bytes()

    def failing_replace(source: object, destination: object) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr("melora.platform.security_journal.checkpoint.os.replace", failing_replace)
    with pytest.raises(OSError):
        write_checkpoint(target, KEYRING, 2, "bb" * 32)
    assert target.read_bytes() == before
    assert [entry.name for entry in tmp_path.iterdir()] == ["journal.checkpoint"]


def test_la_mac_cambia_con_el_contenido_y_con_la_clave() -> None:
    base = checkpoint_mac(KEYRING, 1, "aa" * 32, 1)
    assert checkpoint_mac(KEYRING, 2, "aa" * 32, 1) != base
    assert checkpoint_mac(KEYRING, 1, "bb" * 32, 1) != base
    other = Keyring(active_version=1, keys_by_version={1: bytes(32)})
    assert checkpoint_mac(other, 1, "aa" * 32, 1) != base


def test_la_mac_cambia_si_cambia_key_version() -> None:
    """B4: la version va firmada. Se usa la misma clave maestra en v1 y v2 para aislar el campo del mensaje."""
    master = bytes(range(32))
    keyring = Keyring(active_version=2, keys_by_version={1: master, 2: master})
    assert checkpoint_mac(keyring, 1, "aa" * 32, 1) != checkpoint_mac(keyring, 1, "aa" * 32, 2)


def test_checkpoint_guarda_key_version_y_formato(tmp_path: Path) -> None:
    master = bytes(range(32))
    keyring = Keyring(active_version=3, keys_by_version={3: master})
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, keyring, 4, "cd" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["v"] == 1
    assert content["key_version"] == 3
    assert content["mac"] == checkpoint_mac(keyring, 4, "cd" * 32, 3)


def test_checkpoint_antiguo_sin_key_version_se_reemplaza_aunque_sea_de_generacion_mayor(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    target.write_text(
        json.dumps({"last_generation": 99, "last_sha256": "ee" * 32, "mac": "00"}), encoding="utf-8"
    )
    write_checkpoint(target, KEYRING, 1, "aa" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["last_generation"] == 1
    assert content["key_version"] == KEYRING.active_version


def test_checkpoint_con_generacion_enorme_y_mac_basura_se_reemplaza(tmp_path: Path) -> None:
    """L-A/N1: antes un fichero asi bloqueaba para siempre los checkpoints legitimos."""
    target = tmp_path / "journal.checkpoint"
    target.write_text(
        json.dumps(
            {
                "v": 1,
                "instance_id": str(INSTANCE),
                "key_version": 1,
                "last_generation": 10**9,
                "last_sha256": "ee" * 32,
                "mac": "basura",
            }
        ),
        encoding="utf-8",
    )
    write_checkpoint(target, KEYRING, 3, "cc" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["last_generation"] == 3
    assert content["mac"] == checkpoint_mac(KEYRING, 3, "cc" * 32, 1)


def test_checkpoint_con_key_version_ausente_del_llavero_se_reemplaza(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    other_keyring = Keyring(active_version=7, keys_by_version={7: bytes(range(32))})
    checkpoint_module.write_checkpoint(
        target, other_keyring, 50, "ee" * 32, str(INSTANCE), sha256_at_generation=lambda generation: None,
        contrasted_after=0,
    )
    write_checkpoint(target, KEYRING, 3, "cc" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert (content["last_generation"], content["key_version"]) == (3, 1)


def test_checkpoint_de_otra_instancia_se_reemplaza_aunque_su_mac_sea_valida(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 50, "ee" * 32, str(OTHER_INSTANCE))
    write_checkpoint(target, KEYRING, 3, "cc" * 32)
    content = json.loads(target.read_text(encoding="utf-8"))
    assert content["last_generation"] == 3
    assert content["instance_id"] == str(INSTANCE)


def test_checkpoint_valido_y_mayor_no_se_reemplaza_y_deja_aviso(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 9, "99" * 32)
    before = target.read_bytes()
    with caplog.at_level("WARNING", logger="melora.platform.security_journal.checkpoint"):
        write_checkpoint(target, KEYRING, 4, "44" * 32)
    assert target.read_bytes() == before
    assert [record.getMessage() for record in caplog.records] == ["security_journal.checkpoint_ahead"]


def _advance(target: Path, generation: int, sha256: str, file_lines: dict[int, str]) -> None:
    checkpoint_module.write_checkpoint(
        target, KEYRING, generation, sha256, str(INSTANCE), sha256_at_generation=file_lines.get, contrasted_after=0
    )


def _checkpoint_of(target: Path) -> tuple[int, str]:
    content = json.loads(target.read_text(encoding="utf-8"))
    return content["last_generation"], content["last_sha256"]


def test_checkpoint_no_se_sobrescribe_con_la_misma_generacion_y_otro_sha(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """El ataque: se reescribe la cola y se recalcula la cadena; el vaciado no puede firmar la falsificacion."""
    target = tmp_path / "journal.checkpoint"
    _advance(target, 5, "55" * 32, {5: "55" * 32})
    before = target.read_bytes()
    with caplog.at_level("ERROR", logger="melora.platform.security_journal.checkpoint"):
        _advance(target, 5, "66" * 32, {5: "66" * 32})
    assert target.read_bytes() == before
    message = caplog.records[-1].getMessage()
    assert "tail_replaced" in message and "checkpoint_generation=5" in message and "55" * 32 in message


def test_checkpoint_no_avanza_si_la_linea_de_su_generacion_fue_alterada(tmp_path: Path) -> None:
    """La variante peor: se falsifica por debajo, `api` anexa una pendiente legitima y la cola pasa a G+1."""
    target = tmp_path / "journal.checkpoint"
    _advance(target, 5, "55" * 32, {5: "55" * 32})
    before = target.read_bytes()
    _advance(target, 6, "66" * 32, {5: "ff" * 32, 6: "66" * 32})
    assert target.read_bytes() == before


def test_checkpoint_no_avanza_si_falta_la_linea_de_su_generacion(tmp_path: Path) -> None:
    target = tmp_path / "journal.checkpoint"
    _advance(target, 5, "55" * 32, {5: "55" * 32})
    before = target.read_bytes()
    _advance(target, 6, "66" * 32, {6: "66" * 32})
    assert target.read_bytes() == before


def test_checkpoint_avanza_cuando_la_cola_crece_sin_tocar_lo_anterior(tmp_path: Path) -> None:
    """El caso normal de cada minuto: una comprobacion demasiado estricta lo romperia."""
    target = tmp_path / "journal.checkpoint"
    lines = {5: "55" * 32}
    _advance(target, 5, "55" * 32, lines)
    lines[6] = "66" * 32
    _advance(target, 6, "66" * 32, lines)
    assert _checkpoint_of(target) == (6, "66" * 32)


def test_el_instance_id_va_firmado() -> None:
    assert checkpoint_mac(KEYRING, 1, "aa" * 32, 1) != checkpoint_mac(KEYRING, 1, "aa" * 32, 1, str(OTHER_INSTANCE))


# --- Vaciado periodico --------------------------------------------------------------------------------------


def test_flush_and_checkpoint_sin_anexar_pone_al_dia_un_checkpoint_atrasado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """N2: la cola va por delante del checkpoint y no hay nada que anexar: el vaciado lo corrige igualmente."""
    target = tmp_path / "journal.checkpoint"
    write_checkpoint(target, KEYRING, 1, "aa" * 32)
    tail = writer._FileTail(5, "55" * 32, str(INSTANCE))

    async def fake_flush(engine: object, journal_file: Path, on_appended: object) -> int:
        await on_appended(tail, _StubReader(tail, {1: "aa" * 32, 5: "55" * 32}))  # type: ignore[operator]
        return 0

    _no_mirror_rows(monkeypatch)
    monkeypatch.setattr(startup, "flush", fake_flush)
    appended = asyncio.run(startup.flush_and_checkpoint(object(), tmp_path / "j", KEYRING, target))  # type: ignore[arg-type]

    assert appended == 0
    content = json.loads(target.read_text(encoding="utf-8"))
    assert (content["last_generation"], content["last_sha256"]) == (5, "55" * 32)
    assert content["mac"] == checkpoint_mac(KEYRING, 5, "55" * 32, 1)


def _no_mirror_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_window(monkeypatch)


def _flush_with_tail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tail: object, shas: dict[int, str]):
    async def fake_flush(engine: object, journal_file: Path, on_appended: object) -> int:
        await on_appended(tail, _StubReader(tail, shas))  # type: ignore[operator]
        return 2

    _no_mirror_rows(monkeypatch)
    monkeypatch.setattr(startup, "flush", fake_flush)
    return tmp_path / "journal.checkpoint"


def _flush_over_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, file_rows: list, mirror_rows: list,
    checkpoint_generation: int | None, rows_reader: object = None, ceiling: int | None = None,
):
    """Vaciado cuyo fichero contiene `file_rows`, con el espejo `mirror_rows` (las anexadas) y el checkpoint en G
    (`None`: sin checkpoint, como una instancia nueva o un checkpoint borrado)."""
    journal = tmp_path / "journal.jsonl"
    _write_chain(journal, file_rows)
    lines = [json.loads(line) for line in journal.read_text("utf-8").splitlines()]
    shas = {int(line["generation"]): str(line["sha256"]) for line in lines}
    tail = writer._FileTail(len(lines), shas[len(lines)], str(INSTANCE))
    target = tmp_path / "journal.checkpoint"
    if checkpoint_generation is not None:
        write_checkpoint(target, KEYRING, checkpoint_generation, shas[checkpoint_generation])

    async def fake_flush(engine: object, journal_file: Path, on_appended: object) -> int:
        await on_appended(tail, _StubReader(tail, shas))  # type: ignore[operator]
        return 0

    async def fake_rows(_engine, after, until):
        return [row for row in mirror_rows if after < row.generation <= until]

    _patch_window(monkeypatch, rows_reader or fake_rows, ceiling)
    monkeypatch.setattr(startup, "flush", fake_flush)
    outcome = asyncio.run(
        startup.flush_and_checkpoint_outcome(object(), journal, KEYRING, target)  # type: ignore[arg-type]
    )
    return outcome, target, shas


def test_vaciado_en_caliente_con_la_ventana_falsificada_no_avanza_el_checkpoint_y_no_avala(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El ataque: ventana (3, 6] abierta, linea 5 reescrita (hay fila) y cadena recalculada. El vaciado la veria
    con G intacta y la firmaria; ahora la contrasta con el espejo, bajo el cerrojo, y se niega."""
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[4] = _row(5, digest=_DIGEST_OF_ATTACKER, kind="owner_transferred")
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, forged, truth, 3)

    assert outcome.checkpoint_attests_tail is False
    assert _checkpoint_of(target) == (3, shas[3])  # no avanzo


def test_vaciado_con_la_cola_por_debajo_de_lo_anexado_no_firma_aunque_la_ventana_cuadre(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: fichero truncado a la 4 con la 6 ya anexada. La ventana (3, 4] cuadra; solo lo ve el techo del espejo."""
    truth = [_row(g) for g in range(1, 5)]

    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, 3, ceiling=6)

    assert outcome.checkpoint_attests_tail is False
    assert _checkpoint_of(target) == (3, shas[3])  # no avanzo hasta la 4


def test_vaciado_con_el_techo_del_espejo_en_la_cola_si_avanza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin falso positivo: techo == cola (lo normal) no niega nada. Lo pone rojo un `>=` en vez de `>`."""
    truth = [_row(g) for g in range(1, 5)]

    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, 3, ceiling=4)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (4, shas[4])


def test_si_el_checkpoint_desaparece_entre_la_decision_de_la_ventana_y_la_firma_no_se_firma(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3: se contrasto (3, 6] con el checkpoint en la 3; si se borra durante la consulta, el tramo (0, 3] no se vio."""
    truth = [_row(g) for g in range(1, 7)]
    target = tmp_path / "journal.checkpoint"

    async def rows_then_delete_checkpoint(_engine, after, until):
        target.unlink()
        return [row for row in truth if after < row.generation <= until]

    outcome, _, _ = _flush_over_journal(
        monkeypatch, tmp_path, truth, truth, 3, rows_reader=rows_then_delete_checkpoint
    )

    assert not target.exists()  # no se escribio un checkpoint nuevo en la 6 sobre una ventana a medias
    assert outcome.attested is None  # y la copia no recibe una pareja que nadie contrasto entera


def test_vaciado_normal_con_la_ventana_integra_avanza_el_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La comprobacion de mas congelaria el checkpoint cada minuto: con filas y fichero coincidentes, avanza."""
    truth = [_row(g) for g in range(1, 7)]
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, 3)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (6, shas[6])
    assert outcome.attested == (6, shas[6])  # la pareja que la copia de seguridad vuelve a comprobar


def test_vaciado_con_la_ventana_falsificada_no_devuelve_pareja_avalada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[4] = _row(5, digest=_DIGEST_OF_ATTACKER, kind="owner_transferred")
    outcome, _, _ = _flush_over_journal(monkeypatch, tmp_path, forged, truth, 3)

    assert outcome.attested is None


def test_vaciado_sin_checkpoint_con_la_cadena_recalculada_no_crea_el_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """P1, el ataque real: se borra el checkpoint, se reescribe la linea 5 y se recalcula la cadena. El vaciado
    periodico NO firma un checkpoint nuevo sobre la cadena falsificada y la cola queda sin avalar."""
    truth = [_row(g) for g in range(1, 7)]
    forged = list(truth)
    forged[4] = _row(5, digest=_DIGEST_OF_ATTACKER, kind="owner_transferred")
    with caplog.at_level("ERROR"):
        outcome, target, _ = _flush_over_journal(monkeypatch, tmp_path, forged, truth, None)

    assert not target.exists()
    assert outcome.checkpoint_attests_tail is False
    assert outcome.attested is None
    assert "checkpoint_window_mismatch" in caplog.text
    assert _DIGEST_OF_ATTACKER.hex() not in caplog.text


def test_vaciado_sin_checkpoint_de_una_instancia_nueva_crea_el_primero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lo legitimo: filas y fichero coinciden, sin checkpoint todavia. Arranca y avanza."""
    truth = [_row(g) for g in range(1, 4)]
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, None)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (3, shas[3])
    assert outcome.attested == (3, shas[3])


def test_vaciado_sin_checkpoint_sobre_una_base_restaurada_avanza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Base restaurada de una copia anterior: el fichero llega a la 6 y las filas solo a la 3. Las generaciones
    sin fila se omiten, asi que no se niega lo legitimo."""
    truth = [_row(g) for g in range(1, 7)]
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth[:3], None)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (6, shas[6])


def test_vaciado_sin_checkpoint_contrasta_el_diario_entero_desde_cero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 4)]
    asked: list[tuple[int, int]] = []

    async def recording_rows(_engine, after, until):
        asked.append((after, until))
        return truth

    _flush_over_journal(monkeypatch, tmp_path, truth, truth, None, rows_reader=recording_rows)

    assert asked == [(0, 3)]


def test_el_primer_checkpoint_que_no_se_puede_escribir_no_avala_y_no_niega_el_vaciado(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Es el estado real que la copia de seguridad ve como `attested = None` con un diario no vacio, y por eso
    contrasta (0, ultima]: no se exige pareja, pero tampoco se firma sin contraste."""
    truth = [_row(g) for g in range(1, 4)]

    def full_disk(*_args, **_kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(startup, "write_checkpoint", full_disk)
    outcome, target, _ = _flush_over_journal(monkeypatch, tmp_path, truth, truth, None)

    assert not target.exists()
    assert outcome.checkpoint_attests_tail is True  # ausente no es una negativa (caso tolerado)
    assert outcome.attested is None


def test_vaciado_con_una_ventana_por_encima_del_tope_no_avanza_ni_toma_el_cerrojo_para_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(startup, "MAX_ATTESTED_WINDOW_LINES", 2)
    truth = [_row(g) for g in range(1, 7)]
    asked: list[int] = []

    async def must_not_be_called(_engine, after, until):
        asked.append(after)
        return []

    with caplog.at_level("ERROR"):
        outcome, target, shas = _flush_over_journal(
            monkeypatch, tmp_path, truth, truth, 3, rows_reader=must_not_be_called
        )

    assert asked == []
    assert outcome.checkpoint_attests_tail is False
    assert _checkpoint_of(target) == (3, shas[3])
    assert "checkpoint_window_too_large" in caplog.text


def test_la_consulta_de_filas_tiene_limite_de_servidor_y_de_cliente(monkeypatch: pytest.MonkeyPatch) -> None:
    """P3: con el cerrojo puesto, una base colgada no retiene el cerrojo indefinidamente."""
    statements: list[tuple[str, object]] = []

    class _Result:
        def all(self) -> list:
            return []

        def one(self):
            from types import SimpleNamespace

            return SimpleNamespace(instance_id=str(INSTANCE), journal_generation=0, max_journaled_generation=None)

    class _Connection:
        async def execute(self, statement, parameters=None):
            statements.append((str(statement), parameters))
            return _Result()

        async def rollback(self) -> None:
            return None

    class _Context:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_exc):
            return None

    connections: list[int] = []

    class _Engine:
        def connect(self):
            connections.append(1)
            return _Context()

    asyncio.run(_REAL_READ_MIRROR_WINDOW(_Engine(), 0, 3))  # type: ignore[arg-type]

    # P2: el techo y las filas salen de UNA conexion, tras UN `SET LOCAL`.
    assert len(connections) == 1
    assert "statement_timeout" in statements[0][0] and statements[0][1] == {"milliseconds": "5000"}
    assert "MAX(generation)" in statements[1][0]
    assert "journaled_at IS NOT NULL" in statements[2][0]
    assert len(statements) == 3

    class _HungEngine:
        def connect(self):
            raise_after = asyncio.Event()

            class _Hung:
                async def __aenter__(self):
                    await raise_after.wait()

                async def __aexit__(self, *_exc):
                    return None

            return _Hung()

    monkeypatch.setattr(startup, "_WINDOW_QUERY_CLIENT_TIMEOUT_SECONDS", 0.05)
    with pytest.raises(TimeoutError):
        asyncio.run(_REAL_READ_MIRROR_WINDOW(_HungEngine(), 0, 3))  # type: ignore[arg-type]


def test_vaciado_con_una_fila_pendiente_en_el_rango_avanza(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    truth = [_row(g) for g in range(1, 7)]
    file_rows = list(truth)
    file_rows[4] = _row(5, at_day=9)  # difiere de una fila que sigue pendiente (no sale de la consulta)
    mirror = [row for row in truth if row.generation != 5]
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, file_rows, mirror, 3)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (6, shas[6])


def test_vaciado_tras_restauracion_las_generaciones_sin_fila_se_omiten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth[:3], 3)

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (6, shas[6])


def test_vaciado_sin_poder_leer_las_filas_no_avanza_y_no_lanza(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    truth = [_row(g) for g in range(1, 7)]

    async def broken_rows(_engine, _after, _until):
        raise RuntimeError("base caida")

    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, 3, rows_reader=broken_rows)

    assert outcome.checkpoint_attests_tail is False
    assert _checkpoint_of(target) == (3, shas[3])


def test_un_oserror_al_escribir_el_checkpoint_no_deja_la_cola_como_avalada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disco lleno: el checkpoint vigente sigue atrasado, y se relee para decirlo."""
    truth = [_row(g) for g in range(1, 7)]

    def full_disk(*_args, **_kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(startup, "write_checkpoint", full_disk)
    outcome, target, shas = _flush_over_journal(monkeypatch, tmp_path, truth, truth, 3)

    assert outcome.checkpoint_attests_tail is False
    assert _checkpoint_of(target) == (3, shas[3])


def test_el_vaciado_con_la_negativa_del_checkpoint_no_lanza_y_lo_comunica_solo_en_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Cola recalculada: la linea 1 ya no tiene el sha que el checkpoint (gen 1) firmo.
    target = _flush_with_tail(
        monkeypatch, tmp_path, writer._FileTail(5, "55" * 32, str(INSTANCE)), {1: "ff" * 32, 5: "55" * 32}
    )
    checkpoint_module.write_checkpoint(
        target, KEYRING, 1, "aa" * 32, str(INSTANCE), sha256_at_generation={1: "aa" * 32}.get, contrasted_after=0
    )

    appended =asyncio.run(startup.flush_and_checkpoint(object(), tmp_path / "j", KEYRING, target))  # type: ignore[arg-type]
    outcome = asyncio.run(
        startup.flush_and_checkpoint_outcome(object(), tmp_path / "j", KEYRING, target)  # type: ignore[arg-type]
    )

    assert appended == 2  # los nueve llamadores siguen recibiendo un int y ninguna excepcion
    assert outcome == startup.FlushOutcome(appended=2, checkpoint_attests_tail=False)


def test_el_vaciado_normal_avala_la_cola(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _flush_with_tail(
        monkeypatch, tmp_path, writer._FileTail(5, "55" * 32, str(INSTANCE)), {1: "aa" * 32, 5: "55" * 32}
    )
    checkpoint_module.write_checkpoint(
        target, KEYRING, 1, "aa" * 32, str(INSTANCE), sha256_at_generation={1: "aa" * 32}.get, contrasted_after=0
    )

    outcome =asyncio.run(
        startup.flush_and_checkpoint_outcome(object(), tmp_path / "j", KEYRING, target)  # type: ignore[arg-type]
    )

    assert outcome.checkpoint_attests_tail is True
    assert _checkpoint_of(target) == (5, "55" * 32)


def test_flush_and_checkpoint_con_cola_vacia_no_escribe_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "journal.checkpoint"

    async def fake_flush(engine: object, journal_file: Path, on_appended: object) -> int:
        empty_tail = writer._FileTail(0, GENESIS_PREV)
        await on_appended(empty_tail, _StubReader(empty_tail, {}))  # type: ignore[operator]
        return 0

    monkeypatch.setattr(startup, "flush", fake_flush)
    asyncio.run(startup.flush_and_checkpoint(object(), tmp_path / "j", KEYRING, target))  # type: ignore[arg-type]
    assert not target.exists()


def test_el_vaciado_periodico_vacia_y_se_para_limpio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    async def fake_flush(engine: object, journal_file: Path, keyring: Keyring, checkpoint_file: Path) -> int:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("base caida")  # un fallo no mata el bucle
        return 0

    monkeypatch.setattr(startup, "flush_and_checkpoint", fake_flush)

    async def scenario() -> tuple[int, bool]:
        task = asyncio.create_task(
            run_periodic_flush(
                object(),  # type: ignore[arg-type]
                lambda: KEYRING,
                journal_directory=tmp_path,
                checkpoint_file=tmp_path / "journal.checkpoint",
                interval_seconds=0.01,
            )
        )
        await asyncio.sleep(0.12)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        calls_at_stop = len(calls)
        await asyncio.sleep(0.05)
        return calls_at_stop, len(calls) == calls_at_stop

    calls_at_stop, stayed_stopped = asyncio.run(scenario())
    assert calls_at_stop >= 3  # siguio tras el fallo
    assert stayed_stopped
