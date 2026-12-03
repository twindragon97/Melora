# ADR-0013: Licencia del proyecto Melora

- **Nota 2026-10-06 (D-111).** El owner dijo «no tengo problema que la licencia sea GPL-3», en el contexto de autorizar copiar código de Downtify. **No se registra como la elección de D-61**, por dos motivos: no se llegó a copiar nada -- el hallazgo salió de leer su comportamiento, que D-01 ya permitía -- y el Status sigue en `Proposed` porque este ADR advierte que para Melora, autohospedada y accedida por red con varios usuarios (D-03, D-55), **GPL-3.0 y AGPL-3.0 no se comportan igual**, y esa diferencia es justo la que conviene decidir a propósito y no de pasada. Queda como autorización **disponible** si un milestone posterior la justifica.
- Status: **Accepted (2026-12-03, D-423): GPL-3.0-or-later**, para todo el repositorio, cliente y servidor. La elección la
  hizo el owner al publicar el repositorio en GitHub, con la opción recomendada. Lo que este ADR advierte sobre AGPL-3.0
  sigue siendo cierto: un tercero que ofrezca Melora modificada como servicio no está obligado a publicar sus cambios.
  El owner lo aceptó al elegir.
- Status anterior: **Proposed**, a propósito. **Este ADR no elegía la licencia**; la elección era del owner (D-61).
- Date: 2026-09-12
- Cierra: el residuo de **D-01** ("la licencia concreta de Melora sigue sin fijar") en el sentido que pide **D-61**: presentar alternativas y consecuencias, no decidir.
- Decisiones vinculantes que lo condicionan: **D-01** (MeloraServer se reescribe desde cero; prohibido copiar o traducir código GPL de Downtify), **D-51** (v1 self-hosted, personal y **no comercial**; si aparece uso comercial hay que revisar antes los términos de Last.fm), **D-54** (Python 3.12+; framework abierto en ADR-0010), **D-55** (PostgreSQL obligatorio), **D-60** (matching reimplementado a partir del comportamiento observado de Downtify), **D-61** (este ADR), **D-62** (numeración).
- Depende de: `docs/discovery/downtify-reuse-matrix.md` §"Conclusión de licencia" (Downtify es **GPL-3.0**, sin cabeceras SPDX que aclaren `-only` u `-or-later`; `frontend/` es MIT © 2023 spotDL). Coordina con: ADR-0002 (fronteras de proveedor), ADR-0003 (API + worker separados), ADR-0008 §"Licencias" (ffmpeg como **proceso externo**, nunca enlazado), ADR-0010 (framework web, aún sin decidir), ADR-0011 (contrato REST entre cliente y servidor), ADR-0012 (Last.fm).

> **Aviso.** Esto es análisis de ingeniería sobre consecuencias prácticas, no asesoramiento legal. Si el owner quiere certeza jurídica antes de publicar, el paso es consultar a un profesional, no afinar este documento.

## Context

Melora todavía no se ha publicado ni distribuido, así que hoy la ausencia de licencia no hace daño. Deja de ser inofensiva en el momento exacto en que aparezca cualquiera de estos artefactos: un repositorio público, una imagen de contenedor, un build del cliente en una tienda, o un tercero que quiera contribuir. En ese instante la licencia deja de ser un trámite y pasa a determinar tres cosas que ya están decididas a medias:

1. **Qué puede hacer un tercero con Melora.** D-51 dice que *Melora v1* es personal y no comercial. Eso describe **el uso que hace el owner**, no lo que la licencia permitirá a terceros. Una licencia permisiva autoriza explícitamente lo que D-51 excluye para el proyecto.
2. **Si la frontera con Downtify sigue siendo demostrable.** D-01 y D-60 obligan a reimplementar, no a copiar. Esa obligación no depende de qué licencia elija Melora, pero la licencia elegida cambia **el coste de equivocarse**.
3. **Si el proyecto puede cambiar de idea más adelante.** Una vez publicado con licencia y con contribuciones externas aceptadas, relicenciar deja de ser una decisión del owner y pasa a necesitar el permiso de cada contribuyente.

Hay además una particularidad que hace que la comparación estándar de licencias no sirva copiada de un blog: **Melora es software que se autohospeda y se accede por red, con varios usuarios por instancia** (D-03, D-55, ADR-0003). Ese es precisamente el escenario donde GPL-3.0 y AGPL-3.0 dejan de comportarse igual, y donde MIT y Apache-2.0 tienen el efecto más fuerte y menos evidente.

## Options considered

Para cada opción: **qué permite a terceros · qué obliga a devolver · qué pasa si alguien ofrece Melora como servicio a otros · qué implica para las contribuciones externas.**

### A. MIT

- **Permite:** copiar, modificar, redistribuir, sublicenciar, vender, y **cerrar el código** del fork. Un tercero puede tomar Melora, renombrarla, añadirle lo que quiera y distribuir solo binarios.
- **Obliga a devolver:** nada, salvo conservar el aviso de copyright y el texto de la licencia en las copias.
- **Como servicio a otros:** legalmente libre. Alguien puede montar "MeloraCloud" de pago, con mejoras propias y cerradas, y no debe nada al proyecto ni a sus usuarios. Ni siquiera tiene que decir que se basa en Melora más allá del aviso en los ficheros.
- **Contribuciones:** fricción mínima; por defecto *inbound = outbound* (lo que entra llega bajo MIT). **No concede licencia de patente explícita**: es la diferencia práctica con Apache-2.0.
- **Coste concreto para Melora:** ninguno técnico. El riesgo es de expectativas, no de compatibilidad.

### B. Apache-2.0

- **Permite:** lo mismo que MIT, incluido cerrar forks.
- **Obliga a devolver:** nada de código. Sí obliga a conservar avisos y el fichero `NOTICE` si existe, y a **señalar los ficheros modificados**.
- **Añade sobre MIT:** concesión **explícita de patentes** por parte de cada contribuyente, con **terminación automática** si alguien demanda por patentes al proyecto. Para un proyecto que acepte contribuciones de desconocidos, esto es la diferencia real: con MIT esa concesión es implícita y discutible; con Apache-2.0 está escrita (§3 y §5).
- **Como servicio a otros:** idéntico a MIT. Un servicio cerrado y de pago es legítimo.
- **Contribuciones:** la §5 ya dice que lo aportado entra bajo la misma licencia salvo acuerdo aparte, lo que **hace innecesario un CLA** para el caso normal. Es la opción permisiva con menos ambigüedad legal.
- **Incompatibilidad conocida:** Apache-2.0 **no es compatible con GPL-2.0-only** (sí lo es con GPL-3.0 y con GPL-2.0-**or-later**, que puede tomarse como 3.0). Ver §"Compatibilidad".

### C. GPL-3.0

- **Permite:** usar, modificar y redistribuir, también comercialmente. No prohíbe cobrar.
- **Obliga a devolver:** al **distribuir** (repo, binarios, imagen Docker, paquete de tienda) hay que entregar el código fuente correspondiente bajo GPL-3.0, incluidas las modificaciones. Un fork distribuido no puede cerrarse.
- **Como servicio a otros — el punto importante:** **no dispara ninguna obligación.** Si alguien modifica Melora y la ofrece por red a otros usuarios sin entregarles binarios, no tiene que publicar nada. Esto es el conocido hueco ASP/SaaS. Y como Melora *solo* se usa por red (D-04: en v1 se reproduce por streaming desde el servidor), **ese hueco cubre el modo de uso principal del producto**, no un caso raro.
- **Contribuciones:** *inbound = outbound* bajo GPL-3.0. Relicenciar después exige el permiso de **todos** los contribuyentes; en la práctica, es un camino de ida.
- **Efecto secundario concreto para el cliente Flutter:** GPL-3.0 tiene fricción conocida con la distribución en la App Store de Apple (condiciones de uso que imponen restricciones adicionales, y las cláusulas anti-tivoization). ADR-0011 §Context asume que el usuario puede actualizar la app "desde una tienda"; si esa vía importa, la licencia del **cliente** merece tratarse aparte (opción F).

### D. AGPL-3.0

- **Permite:** lo mismo que GPL-3.0.
- **Obliga a devolver:** lo mismo que GPL-3.0 **más la §13**: si modificas el programa y **permites a usuarios interactuar con él de forma remota a través de una red**, tienes que ofrecer a esos usuarios el código fuente correspondiente de tu versión modificada.
- **Diferencia exacta con GPL-3.0 en el escenario de Melora:** es *justo* el hueco del punto anterior. Tres casos concretos:
  - Un self-hoster que ejecuta Melora **sin modificar** para sí mismo o para su familia: **no cambia nada** respecto a GPL-3.0 (no hay versión modificada; basta con no retirar el aviso de oferta de fuente).
  - Un self-hoster que **parchea** Melora y da cuentas a otras personas en su instancia (que es el modelo multiusuario de D-03 y D-05): con GPL-3.0 no debe nada; con AGPL-3.0 debe ofrecer su versión modificada a esos usuarios.
  - Un tercero que monta un **servicio de hosting de Melora**: con GPL-3.0 puede mantener sus mejoras cerradas indefinidamente; con AGPL-3.0 no.
  - En otras palabras: **para un producto self-hosted accedido por red, GPL-3.0 se comporta casi como una licencia permisiva frente al operador de servicio; AGPL-3.0 es la única de las cuatro que cierra esa puerta.**
- **Contribuciones:** igual que GPL-3.0, con un matiz práctico: muchas empresas prohíben internamente el uso de dependencias AGPL, así que reduce contribuciones de origen corporativo. Para un proyecto personal y no comercial (D-51) eso puede ser irrelevante o incluso deseable.
- **Misma fricción de tienda** que GPL-3.0 para el cliente.

### E. Fuera del enunciado, pero pertinente: source-available no comercial

D-51 dice "no comercial". **Ninguna de las cuatro licencias anteriores prohíbe el uso comercial**, y ninguna licencia de código abierto (criterio OSI) puede hacerlo. Si lo que el owner quiere es exactamente eso, la familia que lo consigue es otra: PolyForm Noncommercial, BUSL, o una licencia propietaria. Consecuencias de tomar ese camino: deja de ser software libre/abierto, complica aceptar contribuciones (la gente espera una licencia conocida), incompatibiliza con cualquier dependencia copyleft, y varias plataformas de empaquetado y distribución lo tratan distinto. Se documenta aquí para que la decisión sea informada, **sin recomendarla**.

### F. Licencia por componente (cliente y servidor por separado)

`MeloraClient` y `MeloraServer` son **programas separados** que se comunican por un contrato REST versionado sobre HTTP (ADR-0003, ADR-0011). Eso permite licenciarlos de forma distinta sin crear una obra combinada, por ejemplo servidor copyleft fuerte y cliente permisivo. Es la única forma de conservar a la vez la protección frente a servicios cerrados y la vía de distribución en tiendas. Coste: dos ficheros `LICENSE`, dos políticas de contribución y la obligación de no mover código de un lado a otro sin pensarlo.

## Compatibilidad con el ecosistema ya decidido

Regla de lectura: una licencia permisiva de una dependencia **no restringe** la licencia de Melora; una dependencia copyleft **sí** puede forzar la licencia de la obra distribuida.

| Dependencia prevista | Licencia | Efecto sobre la licencia de Melora |
|---|---|---|
| **yt-dlp** (D-02, ADR-0002) | Unlicense (dominio público) | Ninguno. Compatible con las cuatro opciones, se use como CLI o como librería. |
| **ytmusicapi** (D-02) | MIT | Ninguno. Compatible con las cuatro. |
| **PostgreSQL** (D-55) | PostgreSQL License (tipo BSD) | Ninguno. Además el servidor de base de datos es un **proceso aparte** al que se habla por protocolo: ni siquiera hay discusión de obra combinada. |
| **Driver de PostgreSQL** | `psycopg` 3 es **LGPL-3.0**; `asyncpg` es Apache-2.0 **[VERIFICAR al fijar versiones]** | LGPL enlazado dinámicamente (que en Python es lo que ocurre al importar un paquete instalado) es compatible con las cuatro, siempre que el usuario pueda sustituir la librería — trivial con `pip`. Si el owner quiere evitar por completo cualquier copyleft en el árbol, `asyncpg` es la variante permisiva. |
| **Framework web (ADR-0010)** | Todos los candidatos realistas del ecosistema Python son permisivos: FastAPI/Litestar MIT, Starlette/Flask/Django BSD-3, aiohttp Apache-2.0 **[VERIFICAR en ADR-0010]** | Ninguno. **La elección de ADR-0010 no condiciona la licencia de Melora**, y a la inversa: la licencia elegida aquí no descarta ningún candidato. Si ADR-0010 acabara proponiendo una pieza copyleft, habría que volver a este ADR. |
| **ffmpeg** (ADR-0008) | LGPL-2.1+ por defecto; **GPL** si la build incluye componentes GPL | ADR-0008 §"Licencias" ya lo resolvió: se invoca como **proceso externo, nunca enlazado**. Eso mantiene a Melora fuera de la discusión de obra derivada **sea cual sea la licencia elegida aquí**. Obligación que subsiste igualmente: si se distribuye una **imagen Docker que empaqueta un ffmpeg GPL**, esa distribución arrastra las obligaciones de ffmpeg (oferta de fuente de ffmpeg), aunque sea mera agregación y no contamine el código de Melora. |
| **mutagen** (evitada en D-01) | **GPL-2.0-or-later** | Es el caso que justifica la regla. Importarla desde MeloraServer crearía una **obra combinada**: al distribuir, el conjunto tendría que ofrecerse bajo GPL (3.0 es posible por el "or later"), sin importar que los ficheros propios dijeran MIT. D-01 lo evitó, y ADR-0004/ADR-0008 lo hacen innecesario porque **el catálogo vive en la base de datos y los tags del fichero son opcionales**. |
| **Flutter y paquetes Dart** | Flutter BSD-3; paquetes habituales MIT/BSD/Apache | Ninguno en general. **Punto a vigilar:** ADR-0008 §2.2 recomienda para escritorio un motor con decodificadores embebidos tipo libmpv/ffmpeg. Las builds preempaquetadas de libmpv suelen incluir componentes GPL. Si el cliente **enlaza** una build GPL, el binario distribuido queda cubierto por GPL aunque los fuentes propios sean permisivos. **[VERIFICAR cuando ADR-0008 fije el motor de escritorio]** |

**Incompatibilidades concretas detectadas:**

1. **Apache-2.0 ⊗ dependencia GPL-2.0-only.** Apache-2.0 es la única de las cuatro que es *incompatible* con GPL-2.0-only. No afecta a ninguna dependencia decidida hoy (mutagen es "or later" y además está descartada), pero sí aparecería si el motor de escritorio o alguna librería de tagging resultara GPL-2.0-only.
2. **MIT o Apache-2.0 ⊗ cualquier dependencia GPL enlazada** (mutagen, una libmpv GPL enlazada en el cliente): no es ilegal, pero el resultado distribuido debe ofrecerse bajo GPL, lo que vacía de efecto práctico la licencia permisiva justo en el artefacto que la gente recibe.
3. **Ninguna licencia de Melora es incompatible con yt-dlp, ytmusicapi, PostgreSQL ni con ningún candidato previsto de ADR-0010.** Ese tramo del stack deja la decisión completamente libre.

## Relación con la frontera de Downtify

**La licencia elegida no relaja la prohibición de D-01, ni siquiera si Melora eligiera GPL-3.0.** Copiar o traducir línea a línea código de Downtify seguiría implicando:

- conservar su copyright y su aviso de licencia, y **marcar los cambios**;
- convertir la parte afectada en **obra derivada de Downtify**, con lo que Melora perdería para siempre la capacidad de relicenciarse (incluido el escenario de revisión comercial que D-51 deja abierto);
- destruir la propiedad que hace útil la frontera: que sea **demostrable**. Una licencia compatible resuelve el permiso, no la trazabilidad.

Prácticas que mantienen la frontera demostrable, tal y como pide D-61 (todas ya iniciadas, se consolidan aquí):

1. **Especificación propia documentada antes de implementar.** Es el camino obligatorio de D-60 (observar → documentar → reimplementar) y ya está aplicado: ADR-0001 declara en su cabecera que describe hechos y heurísticas observados y especifica un algoritmo propio. Todo módulo que tenga un equivalente en Downtify lleva esa misma declaración.
2. **Nada de copia literal, tampoco de tests ni de fixtures.** `downtify-reuse-matrix.md` ya advierte de usar sus casos de test "como especificación, no copiarlos". Los hechos (endpoints, forma de los datos) y las ideas (heurísticas) son reutilizables; la expresión concreta no.
3. **`downtify/` es read-only y queda fuera de cualquier artefacto.** No se vendoriza, no entra en el contexto de build de la imagen ni en ningún paquete distribuible.
4. **Trazabilidad de dependencias y registro de licencias.** Manifiesto de dependencias con versión y licencia de cada una, generado automáticamente y comprobado en CI, más un fichero de avisos de terceros que se distribuya con los artefactos. Es lo que permite responder "de dónde sale cada línea" sin auditar a mano.
5. **Procedencia registrada en los ADR.** Cada decisión que nace de observar Downtify cita el documento de discovery y el comportamiento observado, no el fichero fuente como origen de código.

## Interacción con los términos de Last.fm (D-51)

Tensión real, que este ADR **registra sin resolver**:

- Los términos de la API de Last.fm restringen su uso a escenarios **no comerciales** (el detalle exacto lo debe fijar `integration-researcher` en ADR-0012; D-50 ya prohíbe inventar texto legal). D-51 asume esa restricción para Melora v1.
- Una licencia **permisiva** (MIT, Apache-2.0) autoriza expresamente a un tercero a **usar Melora comercialmente**. Si ese tercero mantiene la integración de Last.fm activa, estaría incumpliendo los términos de Last.fm — no la licencia de Melora, y no por culpa de Melora.
- **Ninguna licencia de código abierto arregla esto**, tampoco GPL-3.0 ni AGPL-3.0: el copyleft obliga a compartir código, no prohíbe cobrar. La única familia que lo prohibiría es la de la opción E, con el coste de dejar de ser software abierto.
- Consecuencia operativa que sí conviene decidir en ADR-0012, independientemente de la licencia: **cada instancia debe aportar su propia clave de API de Last.fm** en lugar de empaquetar una clave del proyecto. Si un fork comercial usara una clave compartida, la revocación afectaría a todos los self-hosters. Esto mitiga el impacto práctico de la tensión, no la tensión en sí.
- Lo que sí debe existir pase lo que pase: un aviso claro en el README y en la documentación de despliegue diciendo que la licencia **no concede derechos sobre el contenido de terceros** ni exime de cumplir los términos de Last.fm, Spotify o YouTube.

## Decision

**No se selecciona licencia.** La elección queda **pendiente exclusivamente del owner** (D-61), y este ADR permanece en `Proposed` hasta que él la tome. Lo que sí queda fijado:

### 1. Régimen provisional, mientras no haya licencia

- Melora **no se publica ni se distribuye** todavía: ni repositorio público, ni imágenes, ni builds del cliente, ni contribuciones externas aceptadas.
- Siguen vigentes sin excepción: no copiar código GPL de Downtify (D-01), reimplementar a partir de especificación propia (D-60), trazabilidad de dependencias y registro de sus licencias (D-61).
- Toda nueva dependencia se acepta **con su licencia anotada** en el mismo cambio que la introduce.

### 2. Checklist obligatorio antes de publicar o distribuir

1. Licencia elegida por el owner y fichero `LICENSE` en la raíz **antes** del primer artefacto público.
2. Decidir si es **una licencia para todo el repositorio o una por componente** (opción F), y si el cliente necesita un régimen distinto por la vía de distribución en tiendas.
3. Titular del copyright y año, y política de cabeceras (recomendable: identificador `SPDX-License-Identifier` por fichero; Downtify no los tiene y por eso no se sabe si es `-only` u `-or-later`).
4. Política de contribuciones: *inbound = outbound* por defecto, con **DCO** o CLA si el owner quiere conservar la opción de relicenciar más adelante (D-51 deja abierto el escenario comercial; sin CLA, esa puerta se cierra en cuanto haya contribuyentes externos).
5. Fichero de avisos de terceros (`THIRD-PARTY-LICENSES` / `NOTICE`) y manifiesto de dependencias con licencias, generado en CI.
6. Verificar la licencia efectiva del **motor de audio de escritorio** de ADR-0008 y del **driver de PostgreSQL** antes de congelar la elección.

> **Punto 6, mitad resuelta el 2026-10-12 (ADR-0018).** El motor de audio de
> escritorio ya está elegido —`media_kit`/libmpv en Windows— y su licencia
> efectiva **está medida sobre el binario que se distribuye**, no deducida del
> paquete:
>
> ```
> mpv v0.36.0-403-g652a1dd907   -Dgpl=false                        → LGPLv2.1+
> FFmpeg 6.0 (Lavf 60.3.100)    --disable-gpl --disable-nonfree
>                               --enable-version3                   → LGPLv3
> ```
>
> Importaba medirlo porque **el paquete de Dart es MIT y eso engaña**: lo que
> se distribuye es un libmpv precompilado que se descarga al compilar, y mpv
> es **GPL** salvo que se construya con banderas LGPL. Si hubiera sido una
> build GPL, habría arrastrado a todo el cliente distribuido.
>
> **Consecuencia para el punto 5, que deja de ser genérica:** LGPL obliga a
> incluir sus avisos y a permitir sustituir la biblioteca. El enlace ya es
> dinámico (es un DLL, se cumple solo), pero **el fichero de avisos de
> terceros no existe todavía**. Eso **bloquea distribuir**, no desarrollar.
>
> **La otra mitad del punto 6, también medida el 2026-10-12:** el driver de
> PostgreSQL, `asyncpg` 0.31.0, es **Apache-2.0** (leído del fichero de
> licencia del paquete instalado). No impone condiciones sobre la licencia de
> Melora; sólo conservar avisos, que es lo que pide el punto 5. **Con esto el
> punto 6 queda cerrado.**
>
> De paso quedan medidos los demás pilares del servidor: `sqlalchemy`,
> `fastapi` y `alembic` son **MIT**. `uvicorn` **no** se pudo identificar con
> certeza desde su fichero local, así que **no se afirma aquí**: lo resolverá
> el manifiesto del punto 5, que es trabajo de CI y no de una lectura a mano.
7. Aviso explícito sobre contenido de terceros y términos de Last.fm, Spotify y YouTube.
8. Nombre y marca "Melora" se tratan **aparte** del código: ninguna de las cuatro licencias concede derechos de marca (Apache-2.0 lo dice expresamente en §6).

### 3. Qué pasa si se publica sin licencia explícita

Es el escenario por defecto y el peor de todos, así que conviene que esté escrito: **sin licencia, se aplica "todos los derechos reservados"**. En la práctica:

- Nadie puede legalmente copiar, modificar, redistribuir ni desplegar Melora, aunque el código esté a la vista. Un self-hoster que ejecute la imagen está en una zona sin permiso expreso.
- Publicar en una plataforma tipo GitHub solo concede lo que otorgan sus condiciones (ver y bifurcar **dentro de la plataforma**), nada más. No es una licencia de uso.
- Las contribuciones recibidas en ese periodo llegan **sin términos claros**, y añadir una licencia después no regulariza por sí sola lo que ya se aceptó: puede hacer falta el consentimiento de cada contribuyente.
- Las copias distribuidas antes de existir la licencia se entregaron sin derechos; añadirla después opera hacia delante, no hacia atrás.
- Efecto perverso: es el régimen **menos abierto de todos**, y suele adoptarse por omisión, no por convicción.

### 4. Recomendación — **no es una decisión**

Presentada como recomendación razonada, tal y como exige D-61. **El owner puede ignorarla sin coste.**

- **Recomendación principal: AGPL-3.0 para `MeloraServer`, y MIT o Apache-2.0 para `MeloraClient`** (opción F). Motivo: Melora es exactamente el tipo de software para el que la diferencia entre GPL-3.0 y AGPL-3.0 es material — se autohospeda, se accede por red y es multiusuario, así que con GPL-3.0 el hueco de red cubriría el modo de uso normal del producto y un hosting comercial cerrado sería perfectamente legítimo. El cliente permisivo mantiene abierta la distribución en tiendas, y ADR-0003/ADR-0011 ya garantizan que cliente y servidor son programas separados que hablan por HTTP.
- **Qué preferencia del owner inclina la balanza hacia cada opción:**

| Si el owner prioriza… | Opción que encaja |
|---|---|
| "Que lo use quien quiera, como quiera, sin fricción" | **MIT** |
| Lo mismo, pero con protección de patentes y reglas claras para contribuciones | **Apache-2.0** |
| "Que los forks **distribuidos** devuelvan el código, y me da igual el hosting cerrado" | **GPL-3.0** |
| "Que quien lo ofrezca **a otros por red** devuelva el código" | **AGPL-3.0** |
| "Que nadie lo use comercialmente" | Ninguna abierta; requiere la **opción E**, con el coste de dejar de ser software abierto |
| Máxima protección del servidor **sin** perder la tienda de apps | **Opción F** (AGPL-3.0 servidor + permisiva cliente) |
| Conservar la posibilidad de relicenciar más adelante (D-51) | Cualquiera **+ CLA** desde la primera contribución externa |

## Rationale

El ADR no decide porque D-61 lo prohíbe expresamente, y porque la elección depende de una preferencia del owner que ningún análisis técnico puede deducir: qué quiere que puedan hacer los demás. Lo que sí es decidible sin él, y por eso se fija, es el **régimen provisional** y el **checklist previo a publicar**: ambos evitan el único desenlace objetivamente malo, que es publicar por accidente sin licencia o con una dependencia copyleft ya enredada en el árbol. La comparación se ha escrito alrededor del hecho arquitectónico que distingue a este proyecto — red, self-hosting y multiusuario — porque es justo donde la comparación genérica de licencias induce a error.

## Consequences

### Positive
- El owner recibe las cuatro opciones con consecuencias concretas para *este* producto, no teoría, y puede decidir sin más investigación previa.
- La frontera con Downtify queda documentada como independiente de la licencia, así que ninguna elección posterior puede usarse para justificar una copia.
- El tramo decidido del stack (yt-dlp, ytmusicapi, PostgreSQL, candidatos de ADR-0010) queda verificado como **neutral**: no descarta ninguna opción.
- El checklist convierte "publicar" en un acto deliberado y con requisitos, no en un `git push` accidental.

### Negative / trade-offs
- Melora sigue sin licencia, y por tanto **no se puede publicar ni aceptar contribuciones** hasta que el owner decida. Es una decisión pendiente que bloquea, no un pendiente inocuo.
- Tres puntos quedan marcados `[VERIFICAR]` (driver de PostgreSQL, framework de ADR-0010, motor de audio de escritorio de ADR-0008). Si alguno resulta copyleft, hay que volver a este ADR.
- La tensión con los términos de Last.fm se registra sin resolver, por diseño: ninguna licencia abierta la resuelve.

## Validation / revisit trigger

Hay que reabrir este ADR si:

1. El owner elige licencia — entonces se pasa a `Accepted`, se rellena la elección y se ejecuta el checklist §2.
2. ADR-0010 propone un framework o dependencia **no permisiva**.
3. ADR-0008 fija un motor de audio de escritorio que **enlaza** una build GPL de libmpv/ffmpeg.
4. Se plantea incorporar cualquier dependencia GPL o LGPL enlazada (el caso mutagen de D-01).
5. Cambia el supuesto de D-51 (aparece uso comercial, monetización o distribución comercial), que además obliga a revisar antes los términos de Last.fm.
6. ADR-0012 documenta términos de Last.fm distintos de los asumidos aquí.
7. Se plantea aceptar la primera contribución externa: antes hay que tener licencia **y** política de contribución.
