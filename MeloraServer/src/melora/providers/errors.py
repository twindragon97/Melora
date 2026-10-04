"""Errores de proveedor: tipados, y nunca confundibles con «no existe».

ADR-0002 §2.3 y §5, e invariante 3 del contrato de matching
(`matching-baseline.md` §14): **prohibido convertir un fallo de proveedor en
«no hay coincidencia»**. Son dos cosas distintas y el producto las trata
distinto: una pista que no existe se descarta; una búsqueda que falló se
reintenta.

Downtify las mezcla -- un fallo de red y un «no encontrado» acaban los dos en el
mismo estado de error de la pista (`matching-baseline.md` §8.2) --, y por eso
una caída de YouTube Music se parecía a una biblioteca llena de canciones
inexistentes. Melora no reproduce eso.

Que sean tipos y no un `bool` en una respuesta es deliberado: un tipo se puede
capturar, y lo que no se captura sube. Un campo se puede ignorar sin que nada
avise.
"""

from __future__ import annotations

from melora.platform.errors import MeloraError


class ProviderError(MeloraError):
    """Base de los fallos de un proveedor externo.

    Quien resuelve **no** debe capturar esta clase para seguir como si no
    hubiera pasado nada: el camino correcto es traducirla al estado
    `fallo_transitorio` y dejar que la pista se reintente.
    """


class UpstreamUnavailable(ProviderError):
    """No se pudo hablar con el proveedor: red, DNS, timeout, 5xx.

    Transitorio por definición. Reintentable con backoff.
    """


class RateLimited(ProviderError):
    """El proveedor está limitando el ritmo.

    Transitorio, pero distinto de `UpstreamUnavailable`: reintentar deprisa
    empeora el problema en vez de arreglarlo.

    **Sin `retry_after_s`.** Lo tuvo, con un docstring que decía «lleva
    `retry_after_s` cuando el proveedor lo dice» -- y nadie lo rellenaba ni lo
    leía (CR-16). YouTube Music no manda esa cabecera, así que el parámetro era
    especulativo en los dos extremos. `code-style.md` pide no introducir
    abstracciones sin consumidor; cuando M13 implemente el backoff de §8.4 y
    tenga de dónde sacar el dato, se añade entonces.
    """


class UpstreamChanged(ProviderError):
    """La respuesta no tiene la forma esperada.

    No es transitorio: significa que el upstream cambió y el adaptador se quedó
    atrás. Se separa de `UpstreamUnavailable` porque el remedio es distinto --
    reintentar no arregla nada, hay que tocar código -- y porque confundirlos
    oculta una rotura real detrás de un reintento eterno.

    `ytmusicapi` es una API interna reconstruida por ingeniería inversa
    (ADR-0002 §2, «API interna frágil»): que esto ocurra es cuestión de tiempo,
    no de mala suerte.
    """
