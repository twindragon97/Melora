"""M24a-1a S4: `writer.py` con dobles de conexion y un directorio temporal.

El comportamiento contra la base real (dos escritores cruzados, N5) es I2.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from melora.platform.keyring import Keyring
from melora.platform.security_journal.format import GENESIS_PREV, build_line, validate_chain
from melora.platform.security_journal import writer as writer_module
from melora.platform.security_journal.writer import (
    JournalCorrupt,
    JournalLockTimeout,
    JournalUnavailable,
    KindClass,
    _ExclusiveFileLock,
    flush,
    kind_class,
    preflight,
    stage,
)
from tests.support.forged_journal_line import forged_line

INSTANCE_ID = uuid4()
USER_ID = uuid4()
DIGEST = bytes(range(32))
AT = datetime(2026, 11, 6, 10, 0, 0, tzinfo=UTC)


class FakeResult:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self._rows = rows

    def one(self) -> SimpleNamespace:
        assert len(self._rows) == 1
        return self._rows[0]

    def first(self) -> SimpleNamespace | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[SimpleNamespace]:
        return self._rows

    def scalar_one(self) -> object:
        return next(iter(vars(self.one()).values()))


class FakeDatabase:
    """Las dos tablas del diario y `app_user`, en memoria."""

    def __init__(self, *, initialized: bool = True) -> None:
        self.generation = 0
        self.entries: dict[int, dict] = {}
        self.statements: list[str] = []
        if initialized:
            # H4: `stage` ya no deja un contador a 0 sin `journal_initialized`; la mayoria de pruebas
            # parten del estado que deja `api` al arrancar (generacion 1).
            asyncio.run(stage(FakeConnection(self), "journal_initialized", {}, None, now=AT))
            self.statements.clear()

    def engine(self) -> FakeEngine:
        return FakeEngine(self)


class FakeConnection:
    def __init__(self, database: FakeDatabase) -> None:
        self._db = database

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def execute(self, statement, params=None) -> FakeResult:
        sql = str(statement)
        params = params or {}
        self._db.statements.append(sql)
        if "FROM security_journal_state FOR UPDATE" in sql:
            return FakeResult(
                [SimpleNamespace(instance_id=INSTANCE_ID, journal_generation=self._db.generation)]
            )
        if "UPDATE security_journal_state" in sql:
            self._db.generation = params["generation"]
            return FakeResult([])
        if "FROM public.app_user" in sql:
            return FakeResult([SimpleNamespace(subject_digest=DIGEST, digest_key_version=1)])
        if "FROM public.user_tombstone" in sql:
            return FakeResult([SimpleNamespace(subject_digest=DIGEST, digest_key_version=1)])
        if "INSERT INTO security_journal_entry" in sql:
            self._db.entries[params["generation"]] = {**params, "journaled_at": None}
            return FakeResult([])
        if "SELECT instance_id, journal_generation FROM security_journal_state" in sql:
            return FakeResult(
                [SimpleNamespace(instance_id=INSTANCE_ID, journal_generation=self._db.generation)]
            )
        if "SELECT MAX(generation) FROM security_journal_entry WHERE journaled_at IS NOT NULL" in sql:
            appended = [g for g, entry in self._db.entries.items() if entry["journaled_at"] is not None]
            return FakeResult([SimpleNamespace(max=max(appended) if appended else None)])
        if "FROM security_journal_entry WHERE journaled_at IS NULL" in sql:
            rows = [
                SimpleNamespace(
                    generation=entry["generation"],
                    kind=entry["kind"],
                    subject_digest=entry["subject_digest"],
                    digest_key_version=entry["digest_key_version"],
                    payload=entry["payload"],
                    at=entry["at"],
                )
                for _, entry in sorted(self._db.entries.items())
                if entry["journaled_at"] is None
            ]
            return FakeResult(rows)
        if "UPDATE security_journal_entry SET journaled_at" in sql:
            entry = self._db.entries.get(params["generation"])
            if entry is not None and entry["journaled_at"] is None:
                entry["journaled_at"] = AT
            return FakeResult([])
        raise AssertionError(f"SQL inesperado: {sql}")


class FakeEngine:
    def __init__(self, database: FakeDatabase) -> None:
        self._db = database

    def connect(self) -> FakeEngine:
        return self

    async def __aenter__(self) -> FakeConnection:
        return FakeConnection(self._db)

    async def __aexit__(self, *exc: object) -> None: ...


def _stage(database: FakeDatabase, kind: str = "credential_changed") -> int:
    connection = FakeConnection(database)
    return asyncio.run(stage(connection, kind, {"via": "self"}, USER_ID, now=AT))


def _lines(journal_file: Path) -> list[str]:
    return journal_file.read_text(encoding="utf-8").splitlines()


def _keyring(*, available: bool = True) -> Keyring:
    keyring = Keyring(active_version=1, keys_by_version={1: b"\x01" * 32})
    if not available:
        object.__setattr__(keyring, "keys_by_version", {})
    return keyring


# --- stage -----------------------------------------------------------------------


def test_stage_bloquea_el_estado_el_ultimo_y_lee_el_digest_de_app_user() -> None:
    database = FakeDatabase()
    generation = _stage(database)

    assert generation == 2
    kinds = [
        "app_user" if "app_user" in sql else "state" if "security_journal_state" in sql else "entry"
        for sql in database.statements
    ]
    # El digest se lee antes; despues del bloqueo del estado solo hay el contador y el espejo.
    assert kinds == ["app_user", "state", "state", "entry"]
    assert "FOR UPDATE" in database.statements[1]
    entry = database.entries[2]
    assert entry["subject_digest"] == DIGEST and entry["digest_key_version"] == 1


def test_stage_incrementa_la_generacion_de_uno_en_uno() -> None:
    database = FakeDatabase()
    assert [_stage(database), _stage(database)] == [2, 3]
    assert database.generation == 3


def test_stage_con_contador_a_cero_escribe_journal_initialized_antes_del_evento() -> None:
    database = FakeDatabase(initialized=False)

    generation = _stage(database, "credential_changed")

    assert generation == 2 and database.generation == 2
    assert sorted(database.entries) == [1, 2]
    assert database.entries[1]["kind"] == "journal_initialized"
    assert database.entries[1]["subject_digest"] is None
    assert database.entries[2]["kind"] == "credential_changed"
    # Un solo bloqueo del contador: todo en la misma transaccion.
    assert sum("FOR UPDATE" in sql for sql in database.statements) == 1


def test_stage_con_contador_mayor_que_cero_deja_una_sola_fila() -> None:
    database = FakeDatabase()  # generacion 1 ya sembrada

    _stage(database, "credential_changed")

    assert sorted(database.entries) == [1, 2]
    assert [database.entries[g]["kind"] for g in (1, 2)] == ["journal_initialized", "credential_changed"]


def test_stage_de_journal_initialized_con_contador_a_cero_no_se_duplica() -> None:
    database = FakeDatabase(initialized=False)

    generation = asyncio.run(stage(FakeConnection(database), "journal_initialized", {}, None, now=AT))
    assert generation == 1
    assert sorted(database.entries) == [1]


def test_user_deleted_lee_el_digest_del_tombstone_y_exige_tombstone_id() -> None:
    database = FakeDatabase()
    connection = FakeConnection(database)
    with pytest.raises(ValueError):
        asyncio.run(stage(connection, "user_deleted", {}, USER_ID))
    asyncio.run(stage(connection, "user_deleted", {}, None, UUID(int=5), now=AT))
    assert any("public.user_tombstone" in sql for sql in database.statements)
    assert not any("public.app_user" in sql for sql in database.statements)


def test_stage_rechaza_payload_con_identidad_antes_de_bloquear_el_estado() -> None:
    database = FakeDatabase()
    with pytest.raises(Exception, match="prohibida"):
        asyncio.run(stage(FakeConnection(database), "credential_changed", {"user_id": "x"}, USER_ID))
    assert not any("security_journal_state" in sql for sql in database.statements)


# --- flush -----------------------------------------------------------------------


def test_flush_escribe_en_orden_y_la_cadena_es_valida(tmp_path: Path) -> None:
    database = FakeDatabase()
    for _ in range(3):
        _stage(database)
    journal_file = tmp_path / "journal.jsonl"

    appended = asyncio.run(flush(database.engine(), journal_file))

    assert appended == 4
    last_generation, _ = validate_chain(_lines(journal_file))
    assert last_generation == 4
    assert all(entry["journaled_at"] is not None for entry in database.entries.values())


def test_flush_se_detiene_en_el_hueco_y_reanuda_despues(tmp_path: Path) -> None:
    database = FakeDatabase()
    for _ in range(3):
        _stage(database)
    # La generacion 2 es de una transaccion aun sin confirmar: no esta en el espejo visible.
    pending_two = database.entries.pop(2)
    journal_file = tmp_path / "journal.jsonl"

    assert asyncio.run(flush(database.engine(), journal_file)) == 1
    assert validate_chain(_lines(journal_file))[0] == 1
    assert database.entries[4]["journaled_at"] is None

    database.entries[2] = pending_two  # el commit llega
    assert asyncio.run(flush(database.engine(), journal_file)) == 3
    assert validate_chain(_lines(journal_file))[0] == 4


def test_flush_no_duplica_si_el_marcado_se_interrumpio(tmp_path: Path) -> None:
    database, journal_file = _flushed_two(tmp_path)
    database.entries[2]["journaled_at"] = None  # el fichero lo tiene; el marcado se perdio

    assert asyncio.run(flush(database.engine(), journal_file)) == 0
    assert len(_lines(journal_file)) == 2
    assert database.entries[2]["journaled_at"] is not None


def _flushed_two(tmp_path: Path) -> tuple[FakeDatabase, Path]:
    database = FakeDatabase()  # generacion 1 (journal_initialized) + una pista: dos filas
    _stage(database)
    journal_file = tmp_path / "journal.jsonl"
    asyncio.run(flush(database.engine(), journal_file))
    return database, journal_file


def test_flush_no_marca_si_el_instance_id_de_la_cola_es_otro(tmp_path: Path) -> None:
    database, _ = _flushed_two(tmp_path)
    foreign = tmp_path / "foreign.jsonl"
    line, _ = build_line(
        kind="credential_changed", instance_id=uuid4(), generation=1, at=AT, subject_digest=DIGEST,
        digest_key_version=1, payload={"via": "self"}, prev=GENESIS_PREV,
    )
    foreign.write_bytes((line + "\n").encode("utf-8"))
    database.entries[1]["journaled_at"] = None

    with pytest.raises(JournalCorrupt):
        asyncio.run(flush(database.engine(), foreign))
    assert database.entries[1]["journaled_at"] is None


def test_flush_se_niega_LIMPIAMENTE_si_la_cola_trae_una_generacion_que_el_escritor_prohibe(
    tmp_path: Path,
) -> None:
    """La asimetria lector/escritor de §6.6, cerrada por el extremo que importa: la FORMA de la negativa.

    El arreglo del 2026-11-30 esta en `parse_line`, que lanza `JournalFormatError`. Lo que esta prueba mide es que
    ese error no se asoma crudo: `_read_tail` lo convierte en `JournalCorrupt`, que es el unico tipo que el
    ARRANQUE sabe volver negativa limpia (`initialize_and_flush_journal` captura solo `JournalCorrupt`, asi que
    cualquier otro tipo cae en el `except Exception` generico con `logger.exception` y el operador ve una traza).

    Donde NO importa, dicho porque yo escribi aqui lo contrario y era falso: los seis sitios de PETICION que llaman
    `flush_and_checkpoint` envuelven en `except Exception` y registran solo la clase, asi que por esa via nunca hubo
    un 500 ni con el error crudo. Lo di por bueno de un informe sin comprobar que hacia el llamador con la excepcion.

    El `match` fija el motivo a proposito: `flush` levanta `JournalCorrupt` desde media docena de sitios, y sin el
    «se nego» solo demostraria que algo fallo (`.claude/rules/testing.md`, 2026-11-30).
    """
    database, _ = _flushed_two(tmp_path)
    forged = tmp_path / "generacion-cero.jsonl"
    forged.write_bytes((forged_line(0, instance_id=INSTANCE_ID, subject_digest=DIGEST) + "\n").encode("utf-8"))
    database.entries[1]["journaled_at"] = None

    with pytest.raises(JournalCorrupt, match="ultima linea del diario invalida: generation empieza en 1"):
        asyncio.run(flush(database.engine(), forged))
    assert database.entries[1]["journaled_at"] is None
    assert len(_lines(forged)) == 1  # no se anexo nada al fichero manipulado


def test_flush_no_marca_si_la_cola_va_por_delante_del_espejo(tmp_path: Path) -> None:
    database, journal_file = _flushed_two(tmp_path)
    database.generation = 1  # base restaurada de una copia anterior; la fila 2 coincide con la cola
    database.entries[2]["journaled_at"] = None

    with pytest.raises(JournalCorrupt):
        asyncio.run(flush(database.engine(), journal_file))
    assert database.entries[2]["journaled_at"] is None
    assert len(_lines(journal_file)) == 2


def test_flush_se_queja_si_el_fichero_va_por_detras_de_lo_que_el_espejo_dio_por_anexado(tmp_path: Path) -> None:
    """P1: truncado a la generacion 1 con la 2 ya anexada. Antes el bucle paraba en silencio y devolvia 0."""
    database, journal_file = _flushed_two(tmp_path)
    journal_file.write_bytes((_lines(journal_file)[0] + "\n").encode("utf-8"))  # write_text traduciria \n a \r\n
    _stage(database)  # pendiente 3: no es contigua a la cola 1

    with pytest.raises(JournalCorrupt):
        asyncio.run(flush(database.engine(), journal_file))
    assert database.entries[3]["journaled_at"] is None
    assert len(_lines(journal_file)) == 1


def test_flush_no_marca_si_la_linea_de_la_cola_difiere_de_la_pendiente(tmp_path: Path) -> None:
    database, journal_file = _flushed_two(tmp_path)
    database.entries[2]["journaled_at"] = None
    database.entries[2]["payload"] = {"via": "otro"}  # misma generacion, otro contenido

    with pytest.raises(JournalCorrupt):
        asyncio.run(flush(database.engine(), journal_file))
    assert database.entries[2]["journaled_at"] is None


def _mirror_overridden_row(database: FakeDatabase, generation: int) -> dict:
    """Fila `tombstones_overridden` pendiente en el espejo, con el contador a su altura."""
    database.generation = generation
    database.entries[generation] = {
        "generation": generation, "kind": "tombstones_overridden", "subject_digest": DIGEST,
        "digest_key_version": 1, "tombstone_id": None, "payload": {"via": "console"}, "at": AT,
        "journaled_at": None,
    }
    return database.entries[generation]


def test_flush_falla_cerrado_con_una_fila_tombstones_overridden_forjada_en_el_espejo(tmp_path: Path) -> None:
    """M25 P9: la clase nace en el fichero; una pendiente de esa clase por encima de la cola se forjo por SQL."""
    database, journal_file = _flushed_two(tmp_path)
    forged = _mirror_overridden_row(database, 3)

    with pytest.raises(JournalCorrupt) as raised:
        asyncio.run(flush(database.engine(), journal_file))
    assert "3" in str(raised.value) and "tombstones_overridden" in str(raised.value)
    assert str(DIGEST) not in str(raised.value)
    assert forged["journaled_at"] is None
    assert len(_lines(journal_file)) == 2


def test_flush_marca_sin_error_una_tombstones_overridden_que_ya_esta_en_el_fichero(tmp_path: Path) -> None:
    """Contraprueba (paso 8 de la reconciliacion): la fila nacio en el fichero y cae por debajo o en la cola."""
    database, journal_file = _flushed_two(tmp_path)
    row = _mirror_overridden_row(database, 3)
    _, previous_hash = validate_chain(_lines(journal_file))
    line, _ = writer_module.build_line_from_mirror_row(SimpleNamespace(**row), INSTANCE_ID, previous_hash)
    with journal_file.open("ab") as handle:
        handle.write((line + "\n").encode("utf-8"))

    assert asyncio.run(flush(database.engine(), journal_file)) == 0
    assert row["journaled_at"] is not None
    assert len(_lines(journal_file)) == 3


def test_flush_sigue_anexando_una_pendiente_de_otra_clase_por_encima_de_la_cola(tmp_path: Path) -> None:
    database, journal_file = _flushed_two(tmp_path)
    _stage(database)

    assert asyncio.run(flush(database.engine(), journal_file)) == 1
    assert len(_lines(journal_file)) == 3


def test_flush_llama_a_on_appended_con_el_bloqueo_puesto(tmp_path: Path) -> None:
    """N4 (H2): dentro del callback otro descriptor no puede tomar el bloqueo, ni siquiera sin espera."""
    database = FakeDatabase()
    journal_file = tmp_path / "journal.jsonl"
    outcomes: list[str] = []

    async def probe_lock(tail: object, sha256_at_generation: object) -> None:
        other = os.open(journal_file, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            try:
                _ExclusiveFileLock(other).acquire(timeout_seconds=0)
            except JournalLockTimeout:
                outcomes.append("bloqueado")
            else:
                outcomes.append("libre")
        finally:
            os.close(other)

    asyncio.run(flush(database.engine(), journal_file, probe_lock))

    assert outcomes == ["bloqueado"]


def test_el_sha_por_generacion_se_lee_desde_otro_hilo_con_el_bloqueo_puesto(tmp_path: Path) -> None:
    """El callback manda las lecturas de fichero a un hilo: el cerrojo es del descriptor, no del hilo."""
    database, journal_file = _flushed_two(tmp_path)
    seen: list[tuple[bool, str | None]] = []
    loop_thread = 0

    async def read_in_thread(tail: object, sha256_at_generation: Callable[[int], str | None]) -> None:
        def read() -> tuple[bool, str | None]:
            return threading.get_ident() != loop_thread, sha256_at_generation(1)

        seen.append(await asyncio.to_thread(read))

    async def scenario() -> None:
        nonlocal loop_thread
        loop_thread = threading.get_ident()
        await flush(database.engine(), journal_file, read_in_thread)

    asyncio.run(scenario())

    assert seen == [(True, json.loads(_lines(journal_file)[0])["sha256"])]


def test_una_doble_cancelacion_no_suelta_el_cerrojo_mientras_un_hilo_lee_el_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La absorcion de cancelaciones se limita a mientras un hilo usa el descriptor (apagado de uvicorn, TaskGroup).
    Si se suelta el cerrojo y se cierra el descriptor con el hilo vivo, ese hilo usa un descriptor ajeno."""
    database, journal_file = _flushed_two(tmp_path)
    thread_started, thread_release = threading.Event(), threading.Event()

    def slow_read(descriptor: int, tail: object, first: int, last: int) -> dict[int, str | None]:
        thread_started.set()
        thread_release.wait(timeout=10)
        return {}

    monkeypatch.setattr(writer_module, "_read_line_hashes", slow_read)

    async def scenario() -> tuple[str, bool]:
        async def reading(tail: object, lookup: object) -> None:
            await asyncio.to_thread(lookup.hashes, 1, 2)  # type: ignore[attr-defined]

        task = asyncio.ensure_future(flush(database.engine(), journal_file, reading))
        while not thread_started.is_set():
            await asyncio.sleep(0.005)
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()  # la segunda llega durante la espera de la rama de cancelacion
        await asyncio.sleep(0.02)
        other = os.open(journal_file, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            try:
                _ExclusiveFileLock(other).acquire(timeout_seconds=0)
                lock_state = "libre"
            except JournalLockTimeout:
                lock_state = "bloqueado"
        finally:
            os.close(other)
        thread_release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        return lock_state, task.cancelled()

    lock_state, cancelled = asyncio.run(scenario())

    assert lock_state == "bloqueado"  # el hilo seguia leyendo y el cerrojo, puesto
    assert cancelled is True  # y se relanza la cancelacion


def test_cancelar_durante_la_escritura_del_checkpoint_no_suelta_el_cerrojo_antes_de_que_acabe(
    tmp_path: Path,
) -> None:
    """P2: el hilo que firma el checkpoint ocupa el testigo de uso; si `flush` soltara el cerrojo con el hilo
    huerfano vivo, ese hilo podria retroceder un checkpoint que otra replica ya avanzo."""
    database, journal_file = _flushed_two(tmp_path)
    writing, release = threading.Event(), threading.Event()

    def slow_write() -> None:
        writing.set()
        release.wait(timeout=10)

    async def scenario() -> str:
        async def signing(tail: object, lookup: object) -> None:
            await asyncio.to_thread(lookup.run_in_use, slow_write)  # type: ignore[attr-defined]

        task = asyncio.ensure_future(flush(database.engine(), journal_file, signing))
        while not writing.is_set():
            await asyncio.sleep(0.005)
        task.cancel()
        await asyncio.sleep(0.05)
        other = os.open(journal_file, os.O_RDWR | getattr(os, "O_BINARY", 0))
        try:
            try:
                _ExclusiveFileLock(other).acquire(timeout_seconds=0)
                lock_state = "libre"
            except JournalLockTimeout:
                lock_state = "bloqueado"
        finally:
            os.close(other)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        return lock_state

    assert asyncio.run(scenario()) == "bloqueado"


def test_run_in_use_no_ejecuta_nada_sobre_un_lector_ya_cerrado(tmp_path: Path) -> None:
    reader = writer_module.LockedLineReader(0, writer_module._FileTail(0, GENESIS_PREV, None))
    reader.close()
    ran: list[bool] = []

    with pytest.raises(writer_module.JournalUnavailable):
        reader.run_in_use(lambda: ran.append(True))
    assert ran == []


def test_la_cancelacion_no_espera_a_un_callback_colgado_en_la_base_de_datos(tmp_path: Path) -> None:
    """Sin hilo sobre el descriptor, cancelar `flush` termina aunque el callback no acabe nunca por si solo."""
    database, journal_file = _flushed_two(tmp_path)

    async def scenario() -> bool:
        started = asyncio.Event()

        async def hung_database(tail: object, lookup: object) -> None:
            started.set()
            await asyncio.Event().wait()

        task = asyncio.ensure_future(flush(database.engine(), journal_file, hung_database))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=3)
        return task.cancelled()

    assert asyncio.run(scenario()) is True


def test_el_lector_de_un_tramo_lee_el_fichero_una_sola_vez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P2: k lineas piden UNA pasada (un `lseek` a 0), no k. Es lo que evita lo cuadratico con el cerrojo puesto."""
    _, journal_file = _flushed_two(tmp_path)
    passes = 0
    original = writer_module._iter_capped_lines

    def counting(descriptor: int):  # type: ignore[no-untyped-def]
        nonlocal passes
        passes += 1
        return original(descriptor)

    monkeypatch.setattr(writer_module, "_iter_capped_lines", counting)

    hashes = writer_module.read_journal_line_hashes(journal_file, 0, 5)

    assert passes == 1
    assert sorted(hashes) == [0, 1, 2, 3, 4, 5]


def test_el_lector_de_un_tramo_corta_en_una_linea_que_excede_el_tope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El mismo tope por linea que `_read_tail`: lo que queda tras la linea excesiva es ausente."""
    _, journal_file = _flushed_two(tmp_path)
    first, second = _lines(journal_file)
    journal_file.write_bytes(b"x" * 80 + b"\n" + second.encode("utf-8") + b"\n")
    monkeypatch.setattr(writer_module, "_TAIL_WINDOW_BYTES", 60)

    descriptor = os.open(journal_file, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        tail = writer_module._FileTail(3, "cc" * 32)
        hashes = writer_module._read_line_hashes(descriptor, tail, 1, 3)
    finally:
        os.close(descriptor)

    assert hashes == {1: None, 2: None, 3: "cc" * 32}


def test_leer_los_sha_de_un_rango_bajo_el_bloqueo(tmp_path: Path) -> None:
    _, journal_file = _flushed_two(tmp_path)
    lines = [json.loads(line) for line in _lines(journal_file)]

    hashes = writer_module.read_journal_line_hashes(journal_file, 0, 3)

    assert hashes == {0: None, 1: lines[0]["sha256"], 2: lines[1]["sha256"], 3: None}


def _write_lines(path: Path, lines: list[bytes]) -> int:
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
    for line in lines:
        os.write(descriptor, line + b"\n")
    return descriptor


def test_read_line_number_encuentra_una_linea_que_llega_en_varios_trozos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(writer_module, "_READ_CHUNK_BYTES", 7)
    descriptor = _write_lines(tmp_path / "j", [b"primera-linea-larga", b"segunda", b"tercera-linea-que-cruza-trozos"])
    try:
        assert list(writer_module._iter_capped_lines(descriptor)) == [
            b"primera-linea-larga", b"segunda", b"tercera-linea-que-cruza-trozos",
        ]
    finally:
        os.close(descriptor)


def test_read_line_number_con_una_linea_que_excede_el_tope_devuelve_ausente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tope y trozo reducidos en la prueba: la linea solo es un poco mayor que el tope, no cientos de megas."""
    monkeypatch.setattr(writer_module, "_READ_CHUNK_BYTES", 16)
    monkeypatch.setattr(writer_module, "_TAIL_WINDOW_BYTES", 100)
    descriptor = _write_lines(tmp_path / "j", [b"y" * 100, b"x" * 101])
    try:
        # 100 bytes justo en el tope pasan; 101 cortan la iteracion
        assert list(writer_module._iter_capped_lines(descriptor)) == [b"y" * 100]
    finally:
        os.close(descriptor)


def test_read_line_number_corta_en_una_linea_anterior_que_excede_el_tope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La linea buscada es corta, pero una anterior excede el tope: ausente, sin leer el fichero entero."""
    monkeypatch.setattr(writer_module, "_READ_CHUNK_BYTES", 16)
    monkeypatch.setattr(writer_module, "_TAIL_WINDOW_BYTES", 100)
    descriptor = _write_lines(tmp_path / "j", [b"x" * 101, b"corta", b"z" * 5000])
    try:
        assert list(writer_module._iter_capped_lines(descriptor)) == []
        assert os.lseek(descriptor, 0, os.SEEK_CUR) < 101 + 16  # paro tras el trozo que cruza el tope
    finally:
        os.close(descriptor)


def test_flush_llama_a_on_appended_tambien_si_no_anexo_nada(tmp_path: Path) -> None:
    """N2: un checkpoint atrasado se corrige aunque no haya pendientes."""
    database, journal_file = _flushed_two(tmp_path)
    tails: list[object] = []

    async def record_tail(tail: object, lookup: object) -> None:
        tails.append(tail)

    appended = asyncio.run(flush(database.engine(), journal_file, record_tail))

    assert appended == 0
    assert [tail.last_generation for tail in tails] == [2]  # type: ignore[attr-defined]


def test_flush_da_al_callback_el_sha_de_cada_generacion_leido_por_el_descriptor_bloqueado(tmp_path: Path) -> None:
    """El sha de una generacion baja sale del fichero sin abrirlo otra vez (un segundo `flock` se colgaria en Linux)."""
    database, journal_file = _flushed_two(tmp_path)
    lines = [json.loads(line) for line in _lines(journal_file)]
    seen: dict[int, str | None] = {}

    async def lookup_all(tail: object, sha256_at_generation: Callable[[int], str | None]) -> None:
        for generation in (0, 1, 2, 3):
            seen[generation] = sha256_at_generation(generation)

    asyncio.run(flush(database.engine(), journal_file, lookup_all))

    assert seen == {0: None, 1: lines[0]["sha256"], 2: lines[1]["sha256"], 3: None}


def test_el_sha_por_generacion_trata_una_linea_ilegible_como_ausente(tmp_path: Path) -> None:
    database, journal_file = _flushed_two(tmp_path)
    _, second = _lines(journal_file)
    journal_file.write_bytes(b"{no es json}\n" + second.encode("utf-8") + b"\n")
    seen: list[str | None] = []

    async def lookup_first(tail: object, sha256_at_generation: Callable[[int], str | None]) -> None:
        seen.append(sha256_at_generation(1))

    asyncio.run(flush(database.engine(), journal_file, lookup_first))

    assert seen == [None]


def test_la_primera_linea_encadena_con_genesis(tmp_path: Path) -> None:
    database = FakeDatabase()
    _stage(database)
    journal_file = tmp_path / "journal.jsonl"
    asyncio.run(flush(database.engine(), journal_file))
    assert json.loads(_lines(journal_file)[0])["prev"] == GENESIS_PREV


def test_flush_sin_pendientes_no_toca_el_fichero(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    assert asyncio.run(flush(FakeDatabase(initialized=False).engine(), journal_file)) == 0
    assert journal_file.read_bytes() == b""


# --- preflight / clases B1 ---------------------------------------------------------


def test_tabla_de_clases() -> None:
    assert kind_class("credential_changed") is KindClass.RESTRICTIVE
    assert kind_class("user_disabled") is KindClass.RESTRICTIVE
    assert kind_class("owner_transferred") is KindClass.EXPANSIVE
    assert kind_class("user_deleted") is KindClass.DELETION
    for kind in ("user_enabled", "role_changed", "permissions_changed"):
        assert kind_class(kind, expands=True) is KindClass.EXPANSIVE
        assert kind_class(kind, expands=False) is KindClass.RESTRICTIVE
        with pytest.raises(ValueError):
            kind_class(kind)


def test_preflight_ok_devuelve_none(tmp_path: Path) -> None:
    for klass in KindClass:
        assert preflight(klass, journal_file=tmp_path / "journal.jsonl", keyring=_keyring()) is None


def _unwritable(tmp_path: Path) -> Path:
    return tmp_path / "no_existe" / "journal.jsonl"


def test_preflight_restrictiva_devuelve_el_fallo_sin_lanzar(tmp_path: Path) -> None:
    failure = preflight(KindClass.RESTRICTIVE, journal_file=_unwritable(tmp_path), keyring=_keyring())
    assert isinstance(failure, JournalUnavailable)


@pytest.mark.parametrize("klass", [KindClass.EXPANSIVE, KindClass.DELETION])
def test_preflight_expansiva_y_borrado_lanzan(tmp_path: Path, klass: KindClass) -> None:
    with pytest.raises(JournalUnavailable):
        preflight(klass, journal_file=_unwritable(tmp_path), keyring=_keyring())


def test_preflight_no_crea_el_fichero(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"

    assert preflight(KindClass.EXPANSIVE, journal_file=journal_file, keyring=_keyring()) is None
    assert not journal_file.exists()


def test_preflight_con_fichero_existente_lo_deja_intacto(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    journal_file.write_bytes(b"x\n")

    assert preflight(KindClass.EXPANSIVE, journal_file=journal_file, keyring=_keyring()) is None
    assert journal_file.read_bytes() == b"x\n"


# --- La marca de «escrito» la pone la primitiva justo tras el fsync (M25 P9), no el llamante al retornar ---


def _initial_line() -> str:
    line, _ = build_line(
        kind="journal_initialized", instance_id=INSTANCE_ID, generation=1, at=AT,
        subject_digest=None, digest_key_version=None, payload={}, prev=GENESIS_PREV,
    )
    return line


def _next_line(tail: object) -> str:
    line, _ = build_line(
        kind="journal_initialized", instance_id=INSTANCE_ID, generation=tail.last_generation + 1, at=AT,  # type: ignore[attr-defined]
        subject_digest=None, digest_key_version=None, payload={}, prev=tail.last_sha256,  # type: ignore[attr-defined]
    )
    return line


def _failing_release(monkeypatch: pytest.MonkeyPatch) -> None:
    original = _ExclusiveFileLock.release

    def release_then_fail(self: _ExclusiveFileLock) -> None:
        original(self)
        raise OSError("fallo al soltar el cerrojo")

    monkeypatch.setattr(_ExclusiveFileLock, "release", release_then_fail)


def _failing_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_fsync(_descriptor: int) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr(writer_module.os, "fsync", broken_fsync)


def test_append_camino_feliz_llama_a_on_written_una_vez_y_escribe(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    journal_file.write_bytes((_initial_line() + "\n").encode("utf-8"))
    calls: list[str] = []

    writer_module.append_lines_to_journal(journal_file, lambda tail: [_next_line(tail)], lambda: calls.append("w"))

    assert calls == ["w"]
    assert len(_lines(journal_file)) == 2


def test_append_un_fallo_al_soltar_el_cerrojo_llega_con_la_marca_ya_puesta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "journal.jsonl"
    journal_file.write_bytes((_initial_line() + "\n").encode("utf-8"))
    calls: list[str] = []
    _failing_release(monkeypatch)

    with pytest.raises(OSError, match="cerrojo"):
        writer_module.append_lines_to_journal(journal_file, lambda tail: [_next_line(tail)], lambda: calls.append("w"))

    assert calls == ["w"]
    assert len(_lines(journal_file)) == 2


def test_append_un_fallo_durante_la_escritura_no_marca_y_deja_el_fichero_como_estaba(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "journal.jsonl"
    journal_file.write_bytes((_initial_line() + "\n").encode("utf-8"))
    before = journal_file.read_bytes()
    calls: list[str] = []
    _failing_fsync(monkeypatch)

    with pytest.raises(OSError, match="disco lleno"):
        writer_module.append_lines_to_journal(journal_file, lambda tail: [_next_line(tail)], lambda: calls.append("w"))

    assert calls == []
    assert journal_file.read_bytes() == before


def test_write_new_camino_feliz_escribe_y_no_lanza(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"

    writer_module.write_new_journal(journal_file, [_initial_line()])

    assert len(_lines(journal_file)) == 1


def test_write_new_un_fallo_tras_el_fsync_es_written_but_not_closed_y_no_deshace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _failing_release(monkeypatch)

    with pytest.raises(writer_module.JournalWrittenButNotClosed) as raised:
        writer_module.write_new_journal(journal_file, [_initial_line()])

    assert isinstance(raised.value, OSError)
    assert len(_lines(journal_file)) == 1


def test_write_new_un_fallo_durante_la_escritura_deja_sin_fichero_y_no_es_written_but_not_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_file = tmp_path / "journal.jsonl"
    _failing_fsync(monkeypatch)

    with pytest.raises(OSError, match="disco lleno") as raised:
        writer_module.write_new_journal(journal_file, [_initial_line()])

    assert not isinstance(raised.value, writer_module.JournalWrittenButNotClosed)
    assert not journal_file.exists()


def test_escritura_parcial_termina_la_linea(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_write = os.write

    def short_write(descriptor: int, data: bytes) -> int:
        return real_write(descriptor, bytes(data)[:7])  # nunca escribe mas de 7 bytes

    monkeypatch.setattr(os, "write", short_write)
    database = FakeDatabase()
    _stage(database)
    journal_file = tmp_path / "journal.jsonl"

    assert asyncio.run(flush(database.engine(), journal_file)) == 2
    monkeypatch.undo()
    assert validate_chain(_lines(journal_file))[0] == 2


def test_escritura_sin_progreso_lanza_sin_marcar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "write", lambda descriptor, data: 0)
    database = FakeDatabase()
    journal_file = tmp_path / "journal.jsonl"

    with pytest.raises(OSError):
        asyncio.run(flush(database.engine(), journal_file))
    assert database.entries[1]["journaled_at"] is None


def test_preflight_sin_k_tombstone_falla_segun_la_clase(tmp_path: Path) -> None:
    journal_file = tmp_path / "journal.jsonl"
    keyring = _keyring(available=False)
    assert isinstance(
        preflight(KindClass.RESTRICTIVE, journal_file=journal_file, keyring=keyring), JournalUnavailable
    )
    with pytest.raises(JournalUnavailable):
        preflight(KindClass.EXPANSIVE, journal_file=journal_file, keyring=keyring)
