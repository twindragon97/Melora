# Tareas en segundo plano: quien las lanza las cierra

Regla pedida por el owner el **2026-10-13**, después de que se le quedaran
tareas huérfanas **tres veces el mismo día**:

> *«si un agente lanza una tarea, que este no se muera y me deje tareas en
> segundo plano ejecutándose infinitamente, sino que la monitorice, y que cada
> quien esté pendiente de lo que ejecute y se asegure de que no se quede
> eternamente ejecutándose»*

## La regla

**Nadie termina su turno dejando un proceso suyo vivo.** Quien lanza algo en
segundo plano tiene dos únicas salidas aceptables:

1. **Esperarlo** antes de entregar su resultado, o
2. **Matarlo** antes de terminar.

Un agente que entrega su informe **con un proceso suyo todavía corriendo no ha
terminado**: ha dejado trabajo en la máquina del owner. Y un agente que se queda
sin turnos debe asumir que nadie va a limpiar por él.

**Antes de informar, barrer lo propio:**

```powershell
Get-Process | Where-Object { $_.ProcessName -match 'python|dart|flutter_tester|node' } |
  Select-Object Id,ProcessName,StartTime,CPU
```

Y matar lo que uno haya lanzado. **No matar** `melora_client`, los `dart` de un
`flutter run`, el demonio de Gradle (`java`) ni `adb fork-server`: pueden ser del
owner o demonios normales de la herramienta. Si hay duda, **leer la línea de
orden completa** antes de matar, y decirlo en el informe en vez de matarlo a
ciegas.

## Lo que de verdad causó las tres veces

Ninguna fue un proceso lento: las tres fueron **comandos que no podían terminar
nunca**.

| cuándo | qué | tiempo vivo |
|---|---|---|
| mañana | `python -` con dos heredocs encadenados: el segundo no le llega, se queda esperando entrada | ∞, uno acumuló **1423 s de CPU** |
| mediodía | `find / -maxdepth 6 -iname "just_audio-*"` dentro del encargo de un subagente | **72 min** |
| tarde | dos subagentes con `find / -path "*/flutter_riverpod-3*/..."` buscando fuentes de un paquete | **60 y 34 min** |

**La causa raíz es la misma las tres veces, y no es descuido: es buscar por
fuerza bruta algo cuya ruta ya está escrita en el proyecto.**

## Prohibiciones concretas, que es lo que evita el problema

1. **Nunca `find /` ni `find ~`.** En esta máquina es un barrido de disco que
   no termina. Para encontrar las fuentes de un paquete de Flutter:
   - `C:\Users\Joel\AppData\Local\Pub\Cache\hosted\pub.dev\<paquete>-<versión>`,
   - o mejor, `.dart_tool/package_config.json` del proyecto, que **ya tiene la
     ruta exacta de cada paquete**.
2. **Nunca un intérprete que lea el programa de la entrada estándar** (`python -`,
   heredocs encadenados con `||`). Escribir el script a un fichero y pasar la
   **ruta**. Es la misma solución que `git commit -F` para los mensajes.
3. **Un comando en segundo plano tiene que poder terminar solo.** Si puede
   quedarse esperando entrada, o recorrer una cantidad de trabajo no acotada,
   **no va a segundo plano**: va en primer plano con un límite de tiempo.
4. **Poner límite de tiempo a lo que no se controla.** Un `timeout` explícito
   convierte un cuelgue en un fallo visible, que es lo que uno quiere.

## Por qué está aquí y no sólo en la memoria del orquestador

Las dos primeras veces lo apunté en mi memoria, que **no llega a los
subagentes**. La tercera la causaron dos subagentes haciendo exactamente lo que
mi nota prohibía. Una regla sobre lo que hacen los agentes vive en
`.claude/rules/`, que ellos sí cargan — y el encargo que los lanza debe
recordárselo cuando vayan a buscar ficheros fuera del repositorio.
