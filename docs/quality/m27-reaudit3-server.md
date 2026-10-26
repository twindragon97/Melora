# M27 · Tercera auditoría de seguridad del servidor (F6–F8)

Sobre `git diff a9c737b9..HEAD -- MeloraServer` (61478da F6, 46348cb F7, 2486945 F8, 72c6767 prueba H4),
2026-10-26, de sólo lectura y sin ejecutar pruebas. Transcrita por el orquestador.

**Veredicto: PASS.** Ninguna vulnerabilidad confirmada; dos hipótesis bajas que no bloquean.

| Punto | Resultado | Evidencia |
|---|---|---|
| F6: ¿la cola del candado de `make_room` crece sin tope? | No en la práctica: sólo llegan los renders que obtuvieron hueco en `image_cpu`, y se juntan por `(hash, perfil)` | `artwork_janitor.py:269-285`, `derivatives.py:97-111,146-173` |
| F6: rotación de caché (H-4 anterior) | Mejor que antes: quien esperó sólo vuelve a desalojar si sigue por encima | `artwork_janitor.py:276-282` |
| F6: fallo | Si la última pasada desalojó 0, quien esperó recibe 0 y no guarda (falla cerrado). Una excepción libera el candado sin contar la pasada | — |
| F7: ¿debilita L5? | No: `.tmp` con `O_EXCL`/`O_NOFOLLOW`, nombre aleatorio, rutas desde un hash validado; `os.replace` no sigue enlaces en el destino; sólo se captura `FileNotFoundError` | `artwork_files.py:71-112` |
| F7: TOCTOU | La ventana ya existía; plantar un enlace exige ser ya el usuario del servicio. No es un modelo de amenaza realista | — |
| F8 | 0 fuera de desarrollo (la comprobación va antes del tope); tope 25 s; un tope negativo daría `sleep(<=0)`, inocuo | `config.py:1335-1373` |
| Prueba H4 | Sin secretos | `tests/integration/test_artwork_original_missing.py` |

## Hipótesis

- **H-5 (baja):** la espera del candado no tiene plazo. Con la base lenta se acumulan esperas (cada una
  con unos KB de WebP), y la ingesta espera con su lease de 60 s: más de unos 30 s permitiría reclamar la
  fila otra vez, lo que sólo duplica trabajo (publicar es idempotente). Remedio opcional: en derivados,
  si el candado está ocupado, servir sin guardar; en ingesta, espera acotada y rechazo por presupuesto.
