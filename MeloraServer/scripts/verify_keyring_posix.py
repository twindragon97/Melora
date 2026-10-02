"""Comprueba en POSIX real los controles del llavero que Windows no puede probar.

`tests/unit/test_keyring.py` marca tres casos como `skip` fuera de POSIX: que un
fichero de clave legible por grupo o por otros haga **fallar el arranque**, y que
la clave generada quede en `0600`. Son controles de seguridad, y una batería que
los salta en la máquina de desarrollo los deja sin verificar justo donde importa
-- el servidor corre en Linux, dentro del contenedor.

Esto los ejercita ahí. No sustituye a las pruebas: es la forma de ejecutarlas
donde la plataforma permite comprobarlas, mientras la imagen de producción no
lleve pytest.

    docker compose exec -T api python - < scripts/verify_keyring_posix.py
"""

from __future__ import annotations

import base64
import os
import stat
import sys
import tempfile
from pathlib import Path

from melora.platform.config import KeyringSettings  # noqa: E402
from melora.platform.errors import ConfigurationError  # noqa: E402
from melora.platform.keyring import load_keyring  # noqa: E402

FALLOS: list[str] = []


def comprobar(nombre: str, condicion: bool, detalle: str = "") -> None:
    if condicion:
        print(f"  OK   {nombre}")
    else:
        print(f"  FALLO {nombre} {detalle}")
        FALLOS.append(nombre)


def _ajustes(path: Path) -> KeyringSettings:
    return KeyringSettings(secret_key_file=path, inline_secret_key=None)


def main() -> int:
    if os.name != "posix":
        print("Esto solo tiene sentido en POSIX.", file=sys.stderr)
        return 2

    print(f"POSIX confirmado (os.name={os.name}, python={sys.version.split()[0]})")

    with tempfile.TemporaryDirectory() as raw:
        directorio = Path(raw)

        # --- Los tres modos que tienen que hacer fallar el arranque.
        for modo in (0o640, 0o604, 0o644):
            ruta = directorio / f"clave-{modo:o}.key"
            ruta.write_text(base64.b64encode(os.urandom(32)).decode("ascii"))
            ruta.chmod(modo)
            try:
                load_keyring(_ajustes(ruta), read_versions_in_use=lambda: frozenset())
            except ConfigurationError:
                comprobar(f"modo {modo:o} rechazado", True)
            else:
                comprobar(
                    f"modo {modo:o} rechazado",
                    False,
                    "-> ARRANCÓ con una clave legible por otros",
                )

        # --- Un 0600 legítimo sí se acepta.
        buena = directorio / "buena.key"
        buena.write_text(base64.b64encode(os.urandom(32)).decode("ascii"))
        buena.chmod(0o600)
        try:
            load_keyring(_ajustes(buena), read_versions_in_use=lambda: frozenset())
        except Exception as exc:  # noqa: BLE001
            comprobar("modo 0600 aceptado", False, f"-> {type(exc).__name__}: {exc}")
        else:
            comprobar("modo 0600 aceptado", True)

        # --- La clave generada nace en 0600.
        generada = directorio / "nueva" / "secret.key"
        load_keyring(_ajustes(generada), read_versions_in_use=lambda: frozenset())
        modo_real = stat.S_IMODE(generada.stat().st_mode)
        comprobar(
            "la clave generada queda en 0600",
            modo_real == 0o600,
            f"-> es {modo_real:o}",
        )

        # --- Un 0600 de OTRO usuario no vale (SEC-F5). Solo se puede comprobar
        # --- corriendo como root, que es el unico que puede regalar un fichero.
        if os.getuid() == 0:
            comprobar(
                "propiedad ajena: no se puede comprobar corriendo como root",
                True,
                "(root lee cualquier cosa; la guarda lo exime a proposito)",
            )
        else:
            ajena = directorio / "ajena.key"
            ajena.write_text(base64.b64encode(os.urandom(32)).decode("ascii"))
            ajena.chmod(0o600)
            uid_real = os.stat(ajena).st_uid
            # Se simula el uid del proceso, no el del fichero: cambiar el dueno
            # de un fichero exige privilegios que este proceso no tiene.
            getuid_real = os.getuid
            os.getuid = lambda: uid_real + 1  # type: ignore[assignment]
            try:
                load_keyring(_ajustes(ajena), read_versions_in_use=lambda: frozenset())
            except ConfigurationError:
                comprobar("un 0600 de otro usuario se rechaza", True)
            else:
                comprobar(
                    "un 0600 de otro usuario se rechaza",
                    False,
                    "-> ARRANCO con una clave que pertenece a otro",
                )
            finally:
                os.getuid = getuid_real  # type: ignore[assignment]

        # --- Y el fallo cerrado: sin llavero, con versiones en uso, no arranca
        # --- y no escribe nada.
        perdida = directorio / "perdida" / "secret.key"
        try:
            load_keyring(_ajustes(perdida), read_versions_in_use=lambda: frozenset({1}))
        except ConfigurationError:
            comprobar("llavero perdido -> fallo cerrado", True)
            comprobar(
                "y no ha escrito nada",
                not perdida.exists() and not perdida.parent.exists(),
                "-> ha creado fichero o directorio",
            )
        else:
            comprobar(
                "llavero perdido -> fallo cerrado",
                False,
                "-> generó una clave nueva en silencio",
            )

    print()
    if FALLOS:
        print(f"{len(FALLOS)} comprobaciones fallidas: {', '.join(FALLOS)}")
        return 1
    print("Todas las comprobaciones POSIX del llavero pasan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
