# M15 · Paquete de prueba del owner

**Árbol entregado:** `main` hasta `994d680`. La revisión y la auditoría se hicieron sobre ese mismo
árbol: la revisión final R1–R4, la auditoría, y los arreglos F1–F14 re-revisados y re-auditados
(`m15-review.md`). **Servidor:** imagen de `api` y `worker` reconstruida el 2026-10-25; la base de
desarrollo migró de `0034` a `0038` sin errores. **Cliente Windows:** Release compilado el 2026-10-25.

Medido por el orquestador antes de entregar:

| Batería | Resultado |
|---|---|
| Cliente | 2342 pruebas en verde, `analyze` limpio |
| Servidor, unitarias | 3074 en verde |
| Servidor, integración | 1323 en verde (la última pasada entera la midió el agente; la anterior, 1315, la medí yo) |
| Pasada de cierre del Gate de concurrencia (G-f) | **2120 en verde** en las topologías A y B (3 h 44 min, código de salida 0) |

**Lo que aquí se pide es lo que las pruebas no ven:** cómo se comporta contra YouTube real, con
dos cuentas, y cómo se siente en pantalla.

## Cómo arrancar

```powershell
& "C:\Users\Joel\Documents\Melora\MeloraClient\build\windows\x64\runner\Release\melora_client.exe"
```

Para el móvil (E3), el emulador o el teléfono con `flutter run`, como siempre. Para E4 y E5 hace falta
**una segunda cuenta**; si no la tienes, créala desde la pantalla de administración.

Pistas reales: busca **AC/DC**, **Avantasia** o **Led Zeppelin**. Para ver la cola hacen falta varias
en espera a la vez, así que usa «Download all» de un álbum de 8 a 12 pistas que aún no tengas.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **E1** | «Download all» de un álbum de ~10 pistas. Mientras descarga, busca otra canción y pulsa Download | Esa canción es **la siguiente en empezar**, y en Downloads aparece con `#1` |
| **E2** | En la lista del álbum, toca la 4.ª pista en cola. Luego toca la que va primera. Luego una «Matching» | La 4.ª pasa a ser la siguiente y las que estaban delante van al final, en su orden; los `#n` de Downloads se renumeran. Tocar la primera no cambia nada. Tocar una «Matching» no hace nada |
| **E2b** | En **Downloads**, toca una fila en cola de ese álbum, y también una que diga «Will be requested as yours finish» si aparece alguna | Sube a la primera de su lote, igual que desde la lista. Antes, la fila pendiente parecía tocable y no hacía nada |
| **E3** | Con descargas en cola, pulsa «Pause all» en escritorio y en móvil | Lo que ya descargaba **termina**; el resto pasa a «Paused by you», sin `#n`; el botón cambia a «Resume all» |
| **E3b** | Con la pausa puesta: pide una canción **nueva**. Pulsa Download sobre una que esté «Paused by you». Lanza otra vez «Download all» de ese álbum | La nueva **arranca** (D-234). La pausada que pediste por su nombre **se reanuda** (D-239). La del «Download all» **sigue en pausa** (D-239) |
| **E3c** | Pulsa «Resume all» | Vuelven los `#n` y la cola sigue sin esperar |
| **E4** | Con la otra cuenta, pide una pista que tú tienes en pausa | Tú la sigues viendo «Paused by you», **sin barra ni porcentaje**, aunque se esté descargando para el otro. Cuando termina, la ves disponible. Si falla, la ves «Failed» con «Try again» (D-238), y «Try again» la vuelve a poner en cola aunque sigas en pausa |
| **E5** | Dos cuentas, con un «Download all» cada una | Se alternan: nunca hay dos descargas de la misma cuenta a la vez mientras la otra tenga algo esperando |
| **E6** | Cancela desde Downloads una canción que pediste suelta y que también estaba en un «Download all» tuyo | Desaparece de la cola **y no vuelve**: tampoco reaparece desde el lote (D-237). La misma canción en el lote de la otra cuenta **sigue** |
| **E7** | Medición de D-230: unas 30 canciones repartidas entre las dos cuentas. Mientras dura, deja corriendo `docker stats` (orden abajo) y apunta el máximo de CPU y memoria del `worker` | Pégame esas dos cifras. Yo mido después el ritmo real (esperado ~180 arranques/hora, nunca por encima de ~200) y si hubo algún bloqueo de YouTube. Apunta qué textos de espera viste |
| **E8** | Revisa los textos y la ubicación del botón | Apruébalos o cámbialos (lista abajo) |

Orden para E7 (PowerShell), en una pestaña aparte:

```powershell
docker stats meloraserver-worker-1
```

### Si pasa durante E7 o en uso normal (no se puede forzar)

- **Freno de YouTube.** La app pone «Downloads are paused for a few minutes so YouTube doesn't block
  this server» unos 5 min, y luego «Downloading one at a time for a while». Apunta cuántas veces y si
  molesta.
- **Riesgo aceptado D3-A-R.** Es un vídeo que siempre da error 403. Su «Try again» repite un freno de
  5 min **sin** escalar. Si lo ves, me lo dices y eliges entre las dos salidas del ADR: que el job pase
  a `failed` sin reintento, o limitar «Try again».

### Textos de E8 (en inglés, como el resto de la app; todos son propuesta y se pueden cambiar)

| Dónde | Texto |
|---|---|
| Botón | «Pause all» / «Resume all» (en móvil, en la cabecera de Downloads) |
| Acción de una pista en cola | «Move up in queue» |
| Espera: pausada por ti | «Paused by you» |
| Espera: pausa del administrador | «Downloads are paused by the administrator» |
| Espera: freno | «Downloads are paused for a few minutes so YouTube doesn't block this server» |
| Espera: recuperación del freno | «Downloading one at a time for a while» |
| Espera: tu límite | «You already have the maximum downloads running at once» |
| Espera: turno | «Waiting for other downloads on this server» |
| Espera: diferida de un lote | «Will be requested as yours finish» |

## Cambios que conviene saber

- **`MELORA_WORKER_RATE_LIMITED_FLOOR_SECONDS` ya no se usa.** Si la tienes puesta en tu `.env`, se
  ignora. Ahora frena el freno automático de la instancia.
- **El worker descarga con 2 a la vez** (`MELORA_WORKER_SLOTS`, 2 por defecto en compose) y espacia los
  arranques unos 20 s.
- **Arrastrar para reordenar no existe.** Se sustituyó por tocar para rotar (D-227).

## Qué necesito de ti

Para cada escenario: **bien**, o qué viste. Las dos cifras de `docker stats` de E7. Tu decisión sobre
los textos de E8. Y, si todo va bien, tu **APROBADO** de M15.
