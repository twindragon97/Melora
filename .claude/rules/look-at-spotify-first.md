# Antes de inventar: mirar cómo lo hace Spotify

Regla pedida por el owner el **2026-10-13**:

> *«como el objetivo de esta app es hacer mi propia versión de Spotify, haz como
> lo hace Spotify. Vamos a poner una regla: si hay algo que no sepas cómo
> solucionarlo, primero investiga cómo Spotify lo hace, y si no eres capaz de
> averiguarlo, investiga cómo lo hacen el resto de apps de música en streaming»*

## La regla

Ante una decisión de **comportamiento, producto o experiencia** que no esté ya
resuelta en los prototipos ni en un ADR, el orden es:

1. **Cómo lo hace Spotify.**
2. Si no se encuentra, **cómo lo hacen otras aplicaciones de música en
   streaming** (YouTube Music, Apple Music, Tidal, Deezer…).
3. Sólo entonces, una solución propia — y **dicha como propia**, no como si
   fuera el estándar.

**No aplica** a decisiones internas de arquitectura o implementación donde
Spotify no es referencia (el esquema de la base de datos, el formato de los
tickets, cómo se compila). Aplica a **lo que el usuario ve y siente**: qué pasa
al pulsar algo, qué se muestra, qué cuenta como escuchada, cómo se comporta una
cola, qué hace un botón cuando no hay nada que hacer.

## Cómo documentar lo que se encuentra

Esto es la mitad de la regla, porque una investigación sin trazabilidad hay que
repetirla:

- **Distinguir la fuente.** Documentación **oficial** de Spotify o del
  fabricante, o **foros y artículos de terceros**. Las dos sirven, pero no valen
  lo mismo y el documento tiene que decir cuál es cuál.
- **Separar estructura de etiquetas.** Lo medido el 2026-10-13 sobre la cola de
  Spotify: la **estructura** de tres secciones y la **prioridad** de la cola
  manual aparecían consistentes en todas las fuentes; los **textos exactos**
  venían de foros y **pueden variar entre versiones**. Lo primero se escribió
  como decisión, lo segundo como propuesta revisable.
- **Guardar los enlaces** en la ficha o el documento de diseño, no sólo en el
  chat.

## Por qué, con los dos casos que la motivaron

**El que la provocó.** Para cortar un bucle del encadenado inventé un umbral de
**un segundo** de reproducción. El owner respondió *«no me convence»* y pidió
investigar. Resultó que:

- un fichero corrupto normalmente **no** produce un final limpio sino un
  **error** de lectura, así que el umbral atacaba el síntoma equivocado;
- lo que el sector usa para «esto se reprodujo» es **contabilizar cuánto sonó**:
  Spotify cuenta un *stream* a los **30 s**, y Last.fm lo tiene **documentado**
  —más de 30 s de duración, y reproducida la mitad o 4 minutos, lo que ocurra
  antes—;
- y para acotar bucles, el patrón es un **contador de fallos consecutivos con
  tope**, no juzgar pista por pista.

O sea que la investigación no sólo corrigió el arreglo: **encontró que esa
contabilidad hace falta de todos modos** para el *scrobbling* de Last.fm, que ya
está planificado. Inventar costaba trabajo que luego habría que tirar.

**El anterior, el mismo día.** Al decidir el modelo de la cola, mirar cómo lo
hace Spotify reveló que maneja **dos listas** y no una, y que la manual tiene
**prioridad**. Eso cambió el diseño entero (ADR-0019) y explicó un texto de la
interfaz que estaba mal desde antes.

## El corolario que importa

**Que algo funcione no significa que esté resuelto como se resuelve.** Las dos
veces de hoy la solución propia *funcionaba* y era peor: la de la cola porque
dejaba una palabra con dos significados, la del bucle porque tapaba un síntoma
que probablemente no existe. **La investigación es más barata que el rediseño.**
