"""`resolve_storage_path` (ADR-0008 §5.2): nunca sirve fuera de la raíz de medios.

Prueba la función directamente, sin pasar por la ruta HTTP: así el caso de
H3 (auditoría de seguridad M17) no depende de que un `byte_size` corrupto
coincida con el tamaño de un directorio para manifestarse.
"""

from __future__ import annotations

from pathlib import Path

from melora.media.servable_audio import resolve_storage_path


def test_una_referencia_normal_resuelve_dentro_de_la_raiz(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    storage_ref = "audio/ab/cd/" + "ab" * 32 + ".webm"
    (media_root / storage_ref).parent.mkdir(parents=True)
    (media_root / storage_ref).write_bytes(b"x")

    resolved = resolve_storage_path(media_root, storage_ref)

    assert resolved == (media_root / storage_ref).resolve()


def test_storage_ref_vacio_no_resuelve_a_la_raiz_de_medios(tmp_path: Path) -> None:
    """H3: `PurePosixPath("").parts` es `()`, así que sin esta comprobación el
    candidato habría sido la propia raíz, que pasa la prueba de "está dentro
    de la raíz" por ser ella misma.
    """
    media_root = tmp_path / "media"
    media_root.mkdir()

    assert resolve_storage_path(media_root, "") is None


def test_storage_ref_punto_tampoco_resuelve_a_la_raiz(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()

    assert resolve_storage_path(media_root, ".") is None


def test_un_absoluto_no_sale_de_la_raiz(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    (tmp_path / "secreto.webm").write_bytes(b"x")

    assert resolve_storage_path(media_root, "/etc/passwd") is None


def test_un_relativo_con_puntos_dobles_no_sale_de_la_raiz(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    (tmp_path / "secreto.webm").write_bytes(b"x")

    assert resolve_storage_path(media_root, "audio/../../secreto.webm") is None


def test_puntos_dobles_con_separador_de_windows_tampoco_sale_de_la_raiz(
    tmp_path: Path,
) -> None:
    """H2 (auditoría de seguridad M17): sin normalizar separadores,
    `PurePosixPath` mete `..\\..\\..\\etc\\passwd` en una sola parte opaca y
    ni `".." in parts` ni `is_absolute()` la detectan. La comprobación final
    (`resolve` + `is_relative_to`) ya lo cerraba igualmente -- esto fija que
    además se rechace por el motivo correcto, no por accidente.
    """
    media_root = tmp_path / "media"
    media_root.mkdir()

    assert resolve_storage_path(media_root, "..\\..\\..\\etc\\passwd") is None


def test_un_absoluto_de_windows_nunca_sale_de_la_raiz(tmp_path: Path) -> None:
    """H2: `C:\\Windows\\win.ini` no es `is_absolute()` para `PurePosixPath`
    (no empieza por `/`), así que el filtro temprano no lo detecta -- depende
    por completo de la comprobación final (`resolve` + `is_relative_to`).

    No se afirma que la llamada devuelva `None`: con un `media_root` que
    comparte la unidad `C:` del propio path, `Path(*parts)` **absorbe** el
    componente `C:` por coincidir con la unidad de la raíz (comportamiento
    medido de `pathlib` en Windows) y el candidato queda dentro de la raíz,
    sin apuntar al fichero real. Lo que la auditoría exige es la invariante:
    nunca se sale de la raíz, sea cual sea el resultado.
    """
    media_root = tmp_path / "media"
    media_root.mkdir()

    resolved = resolve_storage_path(media_root, "C:\\Windows\\win.ini")

    assert resolved is None or resolved.is_relative_to(media_root.resolve())
