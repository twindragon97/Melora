"""Entorno mínimo explícito para los subprocesos de la cadena de adquisición.

Hallazgo H-1, auditoría de seguridad de M13, **confirmado ejecutando, no
deducido**: se lanzó un hijo real sin `env=` explícito (`subprocess.run(...)`
sin esa clave, igual que hacían las tres llamadas que este módulo corrige) y
se le preguntó qué variables veía. Vio `MELORA_DB_WORKER_PASSWORD` -- presente
y con sus 32 caracteres, idéntica a la del proceso padre -- porque
`asyncio.create_subprocess_exec`/`subprocess.Popen` sin `env=` heredan
`os.environ` completo por defecto. No es una suposición sobre cómo podría
comportarse Python: es lo que el propio intérprete hizo al preguntárselo.

Por qué importa en concreto para yt-dlp y no sólo "en general": la imagen del
worker instala `nodejs` a propósito para que yt-dlp pueda resolver los
*challenges* que YouTube plantea (ADR-0010 §4.3 punto 2) -- es decir, yt-dlp
ejecuta JavaScript que llega del origen remoto, y ese `node` hijo hereda lo
mismo que yt-dlp heredaría sin este módulo. Un solver hostil, un volcado de
entorno en un informe de error, o cualquier ejecución de código dentro de esa
cadena deja de ser "puede bajar vídeos" y pasa a ser "tiene la contraseña de
la base de datos" (y, en un despliegue que pase `MELORA_SECRET_KEY` por
variable en vez de por fichero, también la clave con la que se cifran los
secretos de instancia).

Es la misma clase de fallo que ADR-0010 §4.3 punto 5 ya prohíbe para los
**argumentos** de línea de órdenes (visibles para cualquier proceso de la
máquina vía `/proc`), aplicada al **entorno**, que es exactamente igual de
visible para el proceso hijo.

Un único helper, no una lista construida a mano en cada sitio que lanza un
subproceso: tres listas que empiezan iguales divergen la primera vez que
alguien añade una variable a una de ellas y se olvida de las otras dos --
exactamente el problema que este módulo existe para no repetir una cuarta vez.
"""

from __future__ import annotations

import os

#: Lo que yt-dlp y ffprobe necesitan para funcionar como procesos de sistema
#: normales: resolver su propio binario y el de sus dependencias (`node`,
#: `ffmpeg`) vía `PATH`, y `HOME` porque algunas bibliotecas de sistema (y el
#: propio `node`) consultan configuración o caché de usuario ahí.
_ALWAYS_PASSED: tuple[str, ...] = ("PATH", "HOME")

#: Sólo si el operador ya las puso en el entorno del proceso worker: un
#: despliegue detrás de un proxy corporativo las necesita para que el
#: subproceso alcance la red en absoluto, y omitirlas rompería la descarga en
#: ese entorno sin ningún mensaje que explique por qué. No se pasan "siempre
#: con valor por defecto": si el operador no las configuró, el subproceso
#: simplemente no las ve, igual que no vería ninguna otra variable que nadie
#: puso.
_PASSED_IF_PRESENT: tuple[str, ...] = (
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)


def minimal_subprocess_env() -> dict[str, str]:
    """El `env=` explícito que debe recibir **todo** `create_subprocess_exec`
    de la cadena de adquisición (yt-dlp, ffprobe).

    Construye desde cero -- nunca copia `os.environ` y descarta después--,
    para que una variable nueva que alguien añada al proceso del worker
    mañana (incluida cualquier futura `MELORA_*`) no se cuele por omisión:
    tiene que añadirse aquí a propósito, con el mismo razonamiento que ya
    exige `_ALWAYS_PASSED`/`_PASSED_IF_PRESENT`, no heredarse en silencio.
    """
    env: dict[str, str] = {}
    for name in _ALWAYS_PASSED:
        value = os.environ.get(name)
        if value is not None:
            env[name] = value
    for name in _PASSED_IF_PRESENT:
        value = os.environ.get(name)
        if value is not None:
            env[name] = value
    return env
