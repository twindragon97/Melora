# M27 · Paquete de prueba del owner: carátulas

Lo que pediste:
- el servidor saca un **BlurHash** de una miniatura que sólo tiene en memoria;
- el cliente lo pinta al instante, con una **línea brillante** mientras llega la portada buena;
- la portada aparece con un **fundido**;
- una carátula que alguien sigue o guarda se queda **para siempre**; las demás duran **7 días**;
- el BlurHash **no se borra nunca**.

Decisiones: D-245 a D-250. La última es tuya de hoy: el brillo sigue mientras una portada aún se prepara.

**Árbol entregado:** `main` hasta `9956b0c0` (código: `a38c545` y anteriores; lo demás, documentación).

**Servidor:**
- imagen reconstruida hoy sobre el árbol final; la **migración 0039 ya está aplicada** en tu base de desarrollo;
- al levantarla encontré un fallo de despliegue: la API no podía escribir las carátulas porque `media` está
  montado en sólo lectura. Lo arreglé con **F9**: sólo `/data/media/artwork` es escribible, y el audio sigue
  en sólo lectura. Lo comprobé dentro del contenedor.

**Cliente Windows:** compilado en *release*
(`MeloraClient\build\windows\x64\runner\Release\melora_client.exe`).

**Revisión y auditoría:**
- el servidor pasó **3 rondas** de revisión y auditoría;
- el cliente pasó **7 rondas**. Casi todo fue la misma carrera: que, al cerrar sesión, ninguna carátula del
  usuario anterior se quedara en disco para el siguiente. Se cerró con una «bandera de cierre de sesión»
  (CF14) y la última revisión y la última auditoría quedaron en **PASS**;
- las bajas que quedan están en `improvements.md` §30.

**Medido por mí antes de entregar:**
- servidor: **3647** pruebas unitarias y de arquitectura en verde;
- servidor: la integración completa, **1416 en verde y 1 saltada**, sobre el árbol final del servidor;
- cliente: `analyze` limpio y **2670** pruebas en verde;
- **humo de extremo a extremo sobre tu stack**, con la API real: busqué «Sabaton» y obtuve 26 carátulas en
  `pending`. A los 5 s, 17 de 20 estaban `available` y bajé 3 en WebP `p1`. En disco quedaron 25 originales
  y 3 derivados, y en la base 25 filas `available`, todas con BlurHash. Es la primera vez que corre el camino
  real (DNS → CDN de Google), porque las pruebas usan una CDN falsa.

**No medido:** cuántas peticiones de bytes hace una navegación real (T2m) frente al límite de 600/min por
sesión. Sólo hay un análisis estático en `m27-reaudit.md`: haría falta ver unas 200 portadas nuevas por minuto.
Si en C2 ves portadas que se quedan sin cargar al desplazarte rápido, dímelo.

## Cómo arrancar

El servidor ya está levantado. **Ahora sí puedes usar** `docker compose up` cuando quieras.

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraClient; .\build\windows\x64\runner\Release\melora_client.exe
```

Las carátulas de tu biblioteca actual se rellenan solas en segundo plano, poco a poco y con freno. Las
primeras que veas pueden tardar unos segundos.

**Para ver bien el brillo (C3)**, la descarga de portadas va demasiado rápida. Pon en tu `.env` de
`MeloraServer` la línea `MELORA_ARTWORK_DEV_FETCH_DELAY_MS=8000` y reinicia la api:

```powershell
cd C:\Users\Joel\Documents\Melora\MeloraServer; docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d api
```

Después quítala de nuevo.

## Escenarios

| # | Qué hacer | Qué tiene que pasar |
|---|---|---|
| **C1** | Abre Home, tu biblioteca y un álbum que ya tengas | Las portadas salen. Las que aún no estaban muestran primero un **difuminado de sus colores** (BlurHash) y luego la portada con un **fundido** corto |
| **C2** | Busca un artista que **nunca** hayas abierto y entra en él y en uno de sus álbumes | Al principio iniciales o difuminado, y en unos segundos las portadas reales. Nada de cuadros vacíos que se queden así |
| **C3** | Con el retraso de 8 s puesto, repite C2 con otro artista nuevo | Sobre el difuminado aparece la **línea brillante de izquierda a derecha** (a los 0,3 s), **se para como mucho a los 5 s** y la portada llega después con fundido |
| **C4** | Vuelve a una pantalla que ya habías visto | Las portadas salen **al instante**, sin brillo ni fundido (vienen del disco) |
| **C5** | **En el emulador**: Ajustes → Accesibilidad → **Quitar animaciones**, y repite C3 | **Sin brillo y sin fundido**: difuminado quieto y la portada aparece de golpe. En Windows no lo pruebes: no sé si Flutter recibe ese ajuste de Windows, y fallaría por un motivo que no es de M27 |
| **C6** | Cierra sesión, entra con otro usuario (o el mismo) y abre lo mismo | Funciona normal. Las portadas se vuelven a descargar, porque la caché se borra al cerrar sesión (D-249) |
| **C7** | Deja la app abierta en una pantalla con portadas y reinicia la api | Al volver la conexión, las que faltaban llegan solas |
| **C8** | Repite C1–C3 en el móvil (`flutter run`) | Igual que en escritorio |

## Qué necesito de ti

- Para C1–C8: **bien**, o qué viste.
- Si todo va bien, tu **APROBADO** de M27.
