# Registro central de claves de advisory lock

Fecha: 2026-09-12 · Estado: **vivo**. Este documento se actualiza cada vez que un módulo empieza a usar un advisory lock.

## Por qué existe

Cuatro ADR decidieron usar advisory locks de PostgreSQL de forma independiente, y cada uno asumió que su clave era única. **Dos usos que colisionen en la misma clave no producen ningún error**: producen un interbloqueo lógico que se manifiesta como lentitud o como un cuelgue aparentemente aleatorio, y que no aparece en pruebas secuenciales. El riesgo lo señalaron ADR-0005 §5.9 y su residuo 10.

Este registro es la **única fuente de verdad** del espacio de claves. Nadie debe tomar un advisory lock cuya clave no esté aquí.

## Reglas de uso

1. **Forma de dos enteros:** `pg_advisory_xact_lock(classid, objid)`. `classid` identifica el subsistema y sale de la tabla de abajo; `objid` distingue instancias dentro de ese subsistema (por ejemplo, un `user_id`).
2. **Siempre transaccional** (`pg_advisory_xact_lock`), nunca de sesión, salvo justificación escrita en el ADR correspondiente. El lock transaccional se libera solo al commit, al rollback y **al morir el proceso**; el de sesión puede dejar la cola atascada tras un `kill -9`.
3. **Nunca se sostiene durante E/S**: ni red, ni disco, ni llamadas a proveedores externos. La sección crítica es de milisegundos.
4. **`lock_timeout` obligatorio.** Valor de arranque propuesto: 5 s (ADR-0005 §5.9). Agotarlo es un fallo observable, no una espera indefinida.
5. **Orden de adquisición:** si una transacción necesita dos advisory locks, se toman en orden ascendente de `(classid, objid)`. Es la regla que evita interbloqueos entre subsistemas.
6. Toda entrada nueva **cita el ADR y la sección** que la justifica.

## Espacio de claves

> Los valores de `classid` son una asignación **propuesta**, confirmable durante la implementación. Lo vinculante es que sean **distintos entre sí** y que estén registrados aquí.

| `classid` | Subsistema | `objid` | Origen | Propósito |
|---|---|---|---|---|
| 1 | Migraciones de esquema | 0 (global) | ADR-0004 §7 | Un solo proceso aplica migraciones al arrancar |
| 2 | Exclusión de procesos `api` | 0 (global) | ADR-0006 §7 | Que N procesos `api` no compitan en tareas de arranque |
| 3 | Scheduler periódico | 0 (global) | ADR-0003 §55, ADR-0010 | Exclusión del componente periódico dentro de `melora-worker` |
| 4 | Scheduler de adquisición | 0 (global) | ADR-0005 §5.9 | Serializa la decisión de a quién se sirve y el movimiento de relojes virtuales |
| 5 | Estado por usuario: cuota y rangos | `user_id` | ADR-0005 §5.10, §16.6 | Hace atómico el *contar-comparar-insertar* de la cuota de solicitudes activas **y** el recálculo de `effective_rank` cuando cambian los bulks solapados de ese usuario (D-82) |

## Qué queda abierto

1. **Confirmar los valores de `classid`** durante la primera implementación, o sustituirlos por constantes con nombre en un único módulo compartido.
2. Decidir si `objid` para las entradas globales es `0` o el identificador de la instancia, en caso de que alguna vez convivan varias bases de datos lógicas.
3. **Alcance ampliado el 2026-09-12 (D-82):** la clave 5 pasó de cubrir solo la cuota a cubrir también el recálculo de rangos derivados. Cualquier ampliación futura del alcance de una clave se anota aquí, porque cambia qué transacciones compiten entre sí.
4. Añadir una prueba que falle la build si alguien toma un advisory lock con una clave que no esté en este registro.
