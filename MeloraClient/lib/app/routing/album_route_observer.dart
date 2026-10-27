/// Observadores de navegación para las pilas donde vive `AlbumScreen`
/// (ADR-0009 §1, defecto "Queued eterno" reportado por el owner).
///
/// Sirven para una sola cosa: que un álbum ya construido se entere de que ha
/// vuelto a ser el visible tras desecharse la pantalla que lo tapaba (un
/// `push` a otro álbum, seguido de volver atrás). Ni `build` ni
/// `didChangeDependencies` se repiten solos en ese momento -- `ModalRoute`
/// cachea el widget de la página (`_page` en `routes.dart` del propio
/// framework) y lo reutiliza tal cual al reaparecer, así que la única señal
/// fiable de "he vuelto a ser la pantalla visible" es `RouteAware.
/// didPopNext`, y eso exige un `RouteObserver` registrado en el `Navigator`
/// donde vive la ruta.
///
/// Un `NavigatorObserver` no puede observar dos `Navigator` a la vez (aserción
/// en `Navigator.initState`), y el álbum se abre desde las cuatro ramas del
/// móvil y desde el shell de escritorio: hay un observador por pila y la
/// pantalla busca el de la suya con [albumRouteObserverFor].
library;

import 'package:flutter/widgets.dart';

/// Ramas móviles que registran `_detailRoutes()` (Inicio, Buscar, Biblioteca)
/// y shell de escritorio, en este orden. Descargas y Perfil no abren álbumes.
final List<RouteObserver<ModalRoute<void>>> albumRouteObservers =
    List<RouteObserver<ModalRoute<void>>>.generate(
      4,
      (_) => RouteObserver<ModalRoute<void>>(),
    );

const int homeBranchObserver = 0;
const int searchBranchObserver = 1;
const int libraryBranchObserver = 2;
const int desktopShellObserver = 3;

/// El observador que está en el `Navigator` de [context], o `null` si esa pila
/// no tiene ninguno (p. ej. una prueba con un `MaterialApp` sin observadores).
RouteObserver<ModalRoute<void>>? albumRouteObserverFor(BuildContext context) {
  final NavigatorState? navigator = Navigator.maybeOf(context);
  if (navigator == null) {
    return null;
  }
  for (final RouteObserver<ModalRoute<void>> observer in albumRouteObservers) {
    if (observer.navigator == navigator) {
      return observer;
    }
  }
  return null;
}
