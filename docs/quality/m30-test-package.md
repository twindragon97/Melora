# M30 · Paquete de prueba: apariencia (tema claro)

Base del milestone: `a3942bc6`. Diff de cliente: **141 ficheros, 4912 añadidas, 793 borradas**, en **30 commits**.
**El servidor no cambia** en este milestone, así que no hace falta reconstruir la imagen ni migrar nada.

## Lo que M30 es, y lo que NO es todavía

Pediste cuatro cosas el 2026-12-01: **tema claro**, **español**, **revisar que los textos no se salgan** y
**«Reduced motion» con una explicación**.

Entregadas tres:

| lo que pediste | estado |
|---|---|
| Tema claro, alternable desde Apariencia | **hecho** — y es lo que tienes que aprobar tú |
| «Reduced motion» explicado | **hecho** — y además **ahora hace algo**: estaba muerto |
| Que los textos no se salgan | **hecho en lo que el tema toca**; los desbordes de idioma no se pueden medir hasta que haya español |
| Español | **mecanismo hecho, cadenas aparcadas por tu decisión** («esperate, vamos primero a terminar con el tema del diseño del tema claro») |

Del idioma hay **mecanismo completo** y el español **dice lo mismo que el inglés**: 1498 cadenas sin traducir. Tu
diseño trae **~280** (186 móvil + 94 escritorio), que fijan **la voz** pero no el total. Eso es el siguiente trozo,
cuando tú lo abras.

## Tu parte

Lo que yo no puedo decidir es **si la paleta clara te gusta sobre las pantallas de verdad**. Lo demás lo he medido
yo.

1. **Entra en Ajustes → Apariencia** y mira el selector: **Oscuro / Claro / Automático**. «Automático» sigue al
   sistema.
2. **Pon Claro y recorre tus pantallas de siempre**: inicio, búsqueda, artista, álbum, lista, cola, reproductor,
   biblioteca, descargas, y la zona de administración si pasas por ella.
3. Lo que te pido que busques, que es exactamente lo que las pruebas no ven:
   - **Algo ilegible**: texto que se funde con su fondo, o un texto claro sobre una superficie clara.
   - **Algo que ensucie**: un degradado o una sombra que en oscuro queda bien y en claro no pega.
   - **Un texto que se salga** de su caja.
   - **Un sitio que siga oscuro** cuando debería haber cambiado.
4. **Vuelve a Oscuro** y comprueba que **no ha cambiado nada** respecto a lo que ya conocías. Eso es deliberado: el
   tema oscuro es el que tenías y no se ha tocado.
5. **Mira la explicación de «Reduced motion»** y dime si dice lo que esperabas que dijera. Y, ya que hoy decidiste
   que ese ajuste **vive en el aparato** (D-410): enciéndelo, reinicia la app y comprueba que **la pantalla de
   arranque ya no palpita**. Ésa es la parte que antes no funcionaba — y ojo, **sólo** ésa: no todas las
   animaciones de la app consultan el ajuste, y eso ya lo decidimos así en su momento (no se convirtieron los ~30
   sitios). Si ves otra que te moleste, dime cuál.

Si encuentras un color que no te gusta, **dime cuál y en qué pantalla**: la paleta son tokens, así que cambiar uno
cambia todos sus usos de golpe y no hay que ir pantalla por pantalla.

## Qué cambia para ti, en una frase por cosa

- **Hay tema claro**, y es **una sola UI que cambia de paleta**, no dos interfaces. Fue lo que me corregiste tres
  veces y es como está hecho.
- **La paleta clara es la tuya**, la que generó tu propio proyecto de diseño. La primera que propuse yo la
  rechazaste, con razón.
- **Los degradados de marca son idénticos en los dos temas.** Hay una prueba que lo afirma y que vi ponerse roja al
  cambiar uno. Lo que se oscurece en claro son los acentos legibles (`blueLight`, `violetLight`, `pinkLight`), y esa
  distinción la trae tu diseño, no yo.
- **«Reduced motion» ya hace algo.** Antes era un interruptor que se guardaba y no afectaba a ninguna animación.
- **Tus preferencias se guardan por usuario** y sobreviven al reinicio. Antes eran del dispositivo.
- **Un arreglo que no era de M30 y apareció por el camino:** al arrancar, una lectura **lenta** del almacén de
  credenciales se trataba como «no hay sesión» y te echaba fuera. Ahora «tardó» y «no hay» son cosas distintas.

## Medido por mí, sobre este árbol exacto

- `flutter analyze`: **sin avisos**.
- Batería: **`+5394: All tests passed!`** — con la línea de resumen leída, no un código de salida. Son **+41
  pruebas** respecto al inicio del milestone, y cada una la vi en rojo antes de darla por buena.
- **Dos pruebas de arquitectura nuevas** prohíben que vuelvan los colores escritos a mano fuera de
  `lib/app/theme/`. Valen más que las sustituciones: inventariar por clases dejó fuera una clase **cinco veces**.
- La prueba de los **17 degradados** vista en rojo a propósito.

## El recorrido en el emulador, hecho por mí (2026-12-01)

Instalé este árbol en el emulador y recorrí en **tema claro**: arranque, inicio, búsqueda, biblioteca, descargas,
perfil, administración del servidor y la ficha de Apariencia. Legibles y sin desbordes, **salvo dos cosas que
encontré y que ya están arregladas**, las dos abajo.

**Y un apunte de método, porque es lo que las encontró:** el parpadeo de tema **no se ve a ojo**. Lo medí tomando
16 capturas del arranque y calculando el **brillo medio** de cada una:

```
254.1 x10   pantalla NATIVA de Android (fondo blanco con el logo de Flutter), ~10 s
 19.3       <-- primer fotograma de Melora, en OSCURO
230.9 x3    Melora en claro
```

Ese `19.3` es un **fogonazo oscuro a pantalla completa**.

**Y aquí me equivoqué yo, así que lo cuento:** al principio leí esa tira como «pantalla de arranque clara → oscura
→ clara», porque **no abrí ni un fotograma: me fié de los números**. Al abrirlos, el 254.1 resultó ser la pantalla
**de Android**, no la nuestra; la nuestra en claro mide 231. Medir el brillo sirve para **detectar** un cambio,
pero **no para saber qué pantalla es**.

Consecuencia práctica, y es la buena noticia y la mala: el reinicio de tema que arreglé **sí** estaba y **sí**
está arreglado (lo demuestra una prueba que escucha todas las emisiones), pero **ese fotograma oscuro concreto es
otra ventana** —el primer fotograma, antes de leerse la preferencia— y **sigue ahí**. Está anotado en
`improvements.md` §116.

### El recorrido por pantallas, en claro (2026-12-01)

Recorrí **búsqueda, reproducción, reproductor completo, cola, lista de artistas y página de artista**, además de
inicio, biblioteca, descargas, perfil y administración. **Legibles**, salvo **dos cosas que encontré mirando** y
que no había visto ninguna medición ni ninguna de las tres revisiones:

**1. El botón de volver de la cabecera de artista es ilegible en claro.** Círculo gris-morado **oscuro** con el
chevron **casi negro** encima. Lo comparé con el mismo botón en la pantalla de **Cola**, donde sí se ve
(círculo lavanda claro, chevron oscuro), así que el problema no es el icono: **es el fondo del círculo**, que en
una pantalla invierte con el tema y en la otra no. **Arreglado.**

**2. El icono de los estados vacíos casi no se ve.** En «Tu cola está vacía», el icono es blanco al 55 % sobre un
círculo rosa **translúcido**. En oscuro ese círculo queda oscuro y el icono blanco se lee; en claro queda rosa
pálido y el icono **desaparece**. Vale igual para los estados de **error** y **restringido**, que pasan por la
misma línea.

**Lo comprobé antes de tocar nada, y el resultado te afecta: tu propio diseño en claro lo pinta igual**
(`rgba(255,255,255,.55)`, línea 450 del export). O sea que **no es un fallo de nuestra traducción, es del
diseño**. Como tu regla es 1:1, te lo pregunté en vez de decidirlo yo, y **elegiste que invierta** (D-413): mismo
55 %, pero sobre la tinta del tema. **Es la primera desviación consciente del diseño en M30** y está anotada como
tal. Si al verlo prefieres volver a lo literal, se deshace en una línea.

**Lo que esto enseña, y por eso te lo cuento en vez de sólo arreglarlo:** los barridos de color que hice buscaban
**colores escritos a mano**. Estos dos no lo son — son **parejas icono+fondo donde sólo una mitad invierte**, y
sólo se ven **mirando la pantalla**. Van ya **siete** clases de este defecto encontradas de una en una, y **tres
de ellas aparecieron mirando, no midiendo**.

### Y dos decisiones tuyas que salieron de ahí

Las dos las tomaste hoy, y conviene que las reconozcas al probar:

- **D-411 · el tema por omisión es ahora «Automático».** Quien no ha elegido nada sigue al tema del sistema
  (Android, Windows…), igual que ya hacía el idioma. Lo propusiste tú cuando yo te ofrecía tres parches al
  síntoma; **tu respuesta atacaba la causa**, que era que el valor por omisión fuera una elección arbitraria.
- **D-412 · una cuenta sin tema guardado hereda el que el aparato ya está mostrando.** Hacía falta porque cerrar
  sesión **borra** las preferencias de tu cuenta (es la regla D-301 que tú pusiste), así que al volver a entrar
  tu cuenta no tiene nada guardado — y sin esto **perdías el tema y se te apagaba «Reduced motion» cada vez que
  cerrabas sesión y volvías**.

  **Y aquí te debo una precisión, porque al preguntarte te conté el precio más pequeño de los dos.** Te dije que
  una cuenta nueva en tu móvil heredaría tu tema la primera vez. Es verdad, pero la regla es «cuenta **sin valor
  guardado**», y por D-301 **toda** cuenta queda así cada vez que cierra sesión. Así que también pasa esto:
  cierras sesión, otra persona entra en ese aparato y cambia el tema o **apaga el movimiento reducido**, y
  **cuando tú vuelves a entrar lo heredas**. No vuelvo a preguntártelo porque es exactamente lo que ya decían
  D-409 y D-410 —estas tres son preferencias **del aparato**— pero no quiero que lo descubras usándolo.

**Una cosa que notarás la primera vez y no es un fallo:** las preferencias que tu cuenta tenía guardadas en el
emulador quedaron huérfanas al arreglar la clave. La copia del aparato sí se conserva, así que el **tema no se
pierde**; lo que vuelve a su valor de omisión una vez son los otros interruptores (sin cortes y los dos avisos).

### D-412 probado de punta a punta en el aparato (2026-12-02)

Es el camino que **nunca se había ejecutado en un aparato de verdad**, sólo en pruebas. Lo recorrí entero:

1. Puse **tema Claro** y **«Reduced motion» encendido** — los dos **distintos** del valor por omisión, para que la
   prueba midiera algo. (Con Automático y apagado no habría medido nada: son los valores de omisión.)
2. **Cerré sesión.** La pantalla de entrada sale **en claro**, así que la copia del aparato aguantó.
3. **Volví a entrar.** Brillo medio **169.9**, idéntico al de inicio en claro antes de cerrar sesión: **el tema
   sobrevivió**. Y «Reduced motion» **seguía encendido**, comprobado ampliando el interruptor.

**Y de paso, la pantalla de entrada en claro, que nadie había visto:** el **recuadro de la contraseña se ve
perfectamente**, con su caja blanca y su borde. Era tu primera queja con la paleta que rechazaste — *«no se ve el
recuadro del textbox de la contraseña, se fusiona con el fondo»*—, y aquí ya no pasa.

**Lo que SÍ intenté medir y NO conseguí, dicho como tal:** que con «Reduced motion» la pantalla de arranque deje
de palpitar. Medí el brillo de la zona del halo en cuatro fotogramas del arranque y salieron **idénticos**… pero
los fotogramas de antes, **sin** el ajuste puesto, dan **exactamente el mismo valor**. O sea que **mi región de
medida no distingue animado de quieto**, así que la medición **no demuestra nada** en ninguno de los dos sentidos.
Lo que sí hay es una **prueba de widget** que comprueba que el controlador de la animación queda parado y que
reacciona a encender y apagar el ajuste en caliente, vista en rojo antes del arreglo. **Si al probarlo te parece
que sigue palpitando, dímelo: ahí no tengo medición mía que oponer.**

Es el mismo error que ya cometí hoy con otra tira de capturas, y por eso lo escribo en vez de callarlo: **un número
estable sólo significa algo si he comprobado que ese número se mueve cuando debe moverse.**

## Revisión y auditoría: CUATRO vueltas, no una

Es la regla —nada de paquete sin revisar lo que se entrega— y esta vez se cumplió **cuatro veces seguidas**,
porque cada vuelta revisaba el código escrito para arreglar la anterior:

| vuelta | revisión | auditoría | qué encontró |
|---|---|---|---|
| 1 | **BLOCK** | PASS | El atrapamiento en la pantalla de conexión y el `ThemeData` con los colores congelados |
| 2 | **BLOCK** | PASS | El salto de tema al entrar sin valor guardado → **D-411** |
| 3 | **BLOCK** | PASS | La copia del aparato que no se refrescaba, vía una **tabla de transiciones** |
| 4 | **PASS** | PASS | Sólo severidad baja → **regla de parada**, cerrado |

**Lo que esto enseña y es más útil que la lista:** las tres primeras vueltas encontraron, cada una, **una
transición que nadie había recorrido** — reanudar, arrancar sin valor de cuenta, cerrar sesión y volver. Al ver el
patrón, en la cuarta dejé de pedir «otra lectura del diff» y pedí **una tabla**: filas los caminos (arrancar,
reanudar, entrar, cerrar sesión, perder la sesión, segunda cuenta), columnas el estado de partida, y cada celda
contrastada contra tus decisiones. Esa tabla confirmó la celda que yo sospechaba, y **la cuarta vuelta ya no
encontró nada estructural**.

**Y un límite que digo yo, no las puertas:** la revisión leyó línea a línea los ficheros del mecanismo y
**muestreó el resto con `grep`**. No es una lectura completa de los 141 ficheros, y la mayoría de esos ficheros
son sustituciones de color mecánicas.

**Verifiqué yo mismo, midiendo, cada hallazgo antes de mandar arreglarlo. Todos resultaron ciertos.** Lo que no se
arregla está en `improvements.md` §115 y §116, cada cosa con su motivo.

**Verifiqué yo los ocho midiendo, antes de mandar arreglar nada. Los ocho eran ciertos.** Siete se arreglaron; el
octavo —una carrera de milisegundos entre guardar y borrar preferencias, sin ningún secreto de por medio— está en
`improvements.md` §115 con su motivo. Un noveno arreglo salió de mí, no de las puertas: la barra de estado de la
pantalla de arranque. Y un décimo, de rebote, de una consecuencia que yo mismo provoqué al repartir: ver abajo.

Lo que de verdad encontraron, por si te interesa la forma y no la lista:

1. **El bloqueante no era de color, era de atrapamiento.** Si el almacén de credenciales se colgaba del todo, el
   botón de la pantalla de conexión **sólo** reintentaba la sesión guardada y nunca llegaba a conectar: el usuario
   quedaba encerrado. **Eso lo introduje yo en este mismo milestone** al arreglar lo de la sesión perdida. Ahora el
   formulario conecta siempre y «Try again» es un botón aparte, que además avisa mientras espera.
2. **Quedaba una sexta clase de color congelado que mi inventario no veía:** el `ThemeData` de Material construía
   su tipografía leyendo la paleta **activa en ese momento**, no la que le pasaban. O sea que el tema claro
   llevaba, en los menús y en algún texto por omisión, el color de texto del oscuro. Y en modo **Automático** podía
   quedarse así toda la sesión.
3. **Un cuadrado de borde discontinuo invisible** en Descargas, y dos pintores que se habrían quedado con el color
   del tema anterior. La trampa aquí era que arreglar el color sin arreglar el `shouldRepaint` deja el defecto para
   la próxima vez.
4. **Una prueba vieja que no probaba nada:** «cerrar sesión» en esa prueba no cerraba sesión, porque la función que
   usaba conserva el usuario anterior cuando le pasas `null`. Pasaba por el motivo equivocado. Lo encontró un
   agente arreglando otra cosa.
5. **Y un defecto que me inventé yo arreglando otro.** Al sacar los interruptores de la copia del aparato —para
   que los de un usuario no sobrevivan a su cierre de sesión— saqué también **Reduced motion**, que gobierna toda
   la app desde antes de que haya usuario. O sea que quien lo tuviera encendido habría vuelto a ver animarse la
   pantalla de arranque: una regresión de accesibilidad. Corregido: en la copia del aparato van
   **las tres cosas que tienen efecto sin usuario** —tema, idioma y movimiento reducido—, y los otros tres
   interruptores no.
6. **Y una cosa que te dije y era falsa, dicha aquí porque con ella encima tomaste una decisión.** Al preguntarte
   dónde debía vivir «Reduced motion» di por hecho que, con el valor disponible antes de entrar, la pantalla de
   arranque ya lo respetaría. **No lo hacía:** su animación no preguntaba por el ajuste, así que se habría seguido
   animando igual. Lo comprobé después, buscándolo en el código. Está arreglado, así que tu decisión ahora sí
   entrega lo que te dije — pero el que se equivocó fui yo, no el código.

## Lo que queda abierto, y de quién es

- **Las 1498 cadenas de español** — aparcadas por ti, no por mí. Y un matiz que corrige algo que te dije: en un
  aparato puesto en **español**, la app ya sale **en dos idiomas** —los textos de Android en español y los de
  Melora en inglés—, porque el mecanismo está puesto y la tabla vacía. Desaparece solo cuando se traduzcan. Dije
  que el mecanismo iba «sin cambio visible» y en ese caso sí lo hay.
- **Un sitio donde el tema claro puede chirriarte, y lo he comprobado antes de decírtelo:** el mosaico de
  **Artistas** en Biblioteca sale casi negro sobre fondo claro. **No es una conversión que se nos haya escapado:
  tu propio export lo pinta igual.** Los degradados están definidos una sola vez, con colores fijos, fuera de las
  variables de tema, y el de Artistas es `#101427 → #3A1C6B` también en claro. O sea que es el diseño. Si al verlo
  no te gusta, dímelo y lo cambiamos — pero entonces es un cambio **al diseño**, no un arreglo.
- **Posible texto sobre imagen sin degradado** en sitios fuera del barrido que hice. Es la clase de defecto que
  encuentras tú mirando, no yo midiendo.
- **El escritorio en claro: NADIE lo ha mirado, y conviene que lo sepas antes de abrirlo.** Compilé la shell de
  Windows con este árbol y **construye** (`melora_client.exe`, con el `VCToolsVersion` de siempre), y el
  `ThemeData` de escritorio tiene su propia prueba de paleta. Pero **ver** el escritorio en claro necesita mirar tu
  pantalla, así que esa parte es tuya. Y con D-411 importa: **en un Windows en modo claro, la app se abrirá en
  claro por defecto**. Si algo chirría ahí, lo más probable es el **velo de los diálogos**, que en escritorio sigue
  fijo al 70 % mientras que en móvil baja al 42 % en claro (`improvements.md` §116 H, con el motivo de por qué no
  lo toqué por mi cuenta).
- `improvements.md` §110, §112 B-E y §114 siguen abiertos y no son de este milestone.
- **Un aviso que te debo:** mientras recorría el emulador dejé una pista sonando **18 minutos** en tu cuenta
  contra tu servidor, con Last.fm vinculado. **Puede haber salido un scrobble** que tú no pediste. No lo he
  comprobado en Last.fm porque es tu cuenta.
