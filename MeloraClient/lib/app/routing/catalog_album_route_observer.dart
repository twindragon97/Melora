/// Observador de navegación para la pila donde vive `CatalogAlbumScreen`
/// (ADR-0009 §1, defecto "Queued eterno" reportado por el owner).
///
/// Sirve para una sola cosa: que un álbum ya construido se entere de que ha
/// vuelto a ser el visible tras desecharse la pantalla que lo tapaba (un
/// `push` a otro álbum, seguido de volver atrás). Ni `build` ni
/// `didChangeDependencies` se repiten solos en ese momento -- `ModalRoute`
/// cachea el widget de la página (`_page` en `routes.dart` del propio
/// framework) y lo reutiliza tal cual al reaparecer, así que la única señal
/// fiable de "he vuelto a ser la pantalla visible" es `RouteAware.
/// didPopNext`, y eso exige un `RouteObserver` registrado en el `Navigator`
/// donde vive la ruta.
library;

import 'package:flutter/widgets.dart';

final RouteObserver<ModalRoute<void>> catalogAlbumRouteObserver =
    RouteObserver<ModalRoute<void>>();
