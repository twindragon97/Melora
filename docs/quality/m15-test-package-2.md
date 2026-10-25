# M15 · Paquete de prueba 2 del owner: el feedback

Responde a tu primera prueba de M15 (2026-10-25), en la que señalaste tres problemas:

1. al subir una canción en la cola no sabías si había funcionado;
2. «Resume all» tampoco daba ninguna señal;
3. la barra «se teletransportaba».

Antes de tocar nada se investigaron guías publicadas, estudios y lo que hacen Spotify y otras apps. De
ahí salió la guía permanente `docs/architecture/ui-feedback-guide.md`, más la regla
`.claude/rules/ui-feedback.md`, que obliga a leerla. Tú elegiste las opciones **D-240**, **D-241** y
**D-242**.

**Árbol entregado:** `main` hasta `c385834`.

**Servidor:** imagen reconstruida el 2026-10-25 a las 12:29. Incluye V0: las filas en cola llevan su lote,
para que la app no tenga que adivinarlo.

**Cliente Windows:** compilación Release del 2026-10-25.

**Revisión y auditoría:**
- la primera revisión de este trabajo **bloqueó** por dos defectos: el rechazo de rotar no avisaba, y un
  cambio ajeno deshacía lo optimista;
- se arreglaron en V0–V3;
- después, revisión y auditoría en verde sobre ese mismo árbol;
- las bajas que quedan están aceptadas en `improvements.md` §29.

**Medido por el orquestador antes de entregar:**
- cliente: 2415 pruebas en verde y `analyze` limpio;
- servidor: 3077 unitarias en verde y la integración de cola, rotación y pausa en verde.

## Cómo arrancar

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **F1** | En un álbum con «Download all» en marcha, toca la 4.ª o 5.ª pista en cola | La fila **se resalta al instante** (fondo azul que se desvanece) y sale abajo **«Downloads next»** |
| **F2** | Ve a **Downloads** y toca una fila en cola que no sea la primera | La fila **sube al instante** a su nuevo puesto con un deslizamiento corto, queda resaltada y a la vista, los `#n` se renumeran y sale «Downloads next». Cuando llega la respuesta del servidor, **no salta** |
| **F3** | Toca la primera de la cola | No se mueve nada (ya es la siguiente) |
| **F4** | Toca dos filas seguidas, rápido | Las dos suben y ninguna vuelve atrás |
| **F5** | Con descargas en cola, pulsa «Pause all» y luego «Resume all» | El botón **cambia al instante**. Al pausar, las filas pasan a «Paused by you» y sale «Downloads paused». Al reanudar, las filas pasan a **«Waiting to start»** y sale «Downloads resumed». Al rato arrancan solas, **sin volver a «Paused by you»** entre medias |
| **F6** | Mira una descarga mientras valida o mientras no se sabe su tamaño | La barra **va y vuelve** con suavidad, sin saltar al principio |
| **F7** | Lo mismo en el móvil (`flutter run`) | Igual que en escritorio |

### Si pasa, mejor (no se puede forzar)

- **Rechazo del servidor al rotar.** Pasa, por ejemplo, si la canción empezó a descargarse justo en ese
  instante. La fila vuelve a su sitio y sale **«Can't move this track right now»**.

## Dos cosas que decides tú

Las anoté como desviaciones de la guía, pero son decisión tuya:

1. **«Waiting to start» y las demás esperas son sólo texto, sin animación.** La guía dice que una espera
   debería moverse un poco, para que no parezca parada. ¿Lo dejas así o abro una pieza para darles
   movimiento a **todas** las esperas?
2. **Al rotar se anuncia «Downloads next», no el número de puesto.** ¿Te vale o prefieres que diga el
   número («#1 in queue»)?

## Qué necesito de ti

- Para F1–F7: **bien**, o qué viste.
- Tu respuesta a las dos preguntas.
- Si todo va bien, tu **APROBADO** de M15. El paquete 1 (`m15-test-package.md`) sigue valiendo para el
  resto del milestone.
