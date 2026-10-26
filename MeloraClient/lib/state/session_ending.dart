/// Bandera síncrona de «la sesión se está cerrando» (M27 CF14, RA5-1).
///
/// La pone `SessionController` antes de la primera espera del cierre y la baja
/// en tres sitios: `_resetToAuthRequired`, el `catch` de `tokenStore.clear()`
/// (que relanza) y `resume` en la rama `RefreshSessionEnded`, donde no hay
/// reinicio posterior. No se persiste: un cierre interrumpido no deja una
/// bandera obsoleta. Mientras está puesta, nada de carátulas del usuario que
/// sale puede pedirse ni entrar en el almacén (cargador `null`, fusiones sin
/// efecto, sincronización en tiempo real sin suscribir).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

class SessionEnding extends Notifier<bool> {
  @override
  bool build() => false;

  // ignore: use_setters_to_change_properties
  void set({required bool isEnding}) => state = isEnding;
}

final NotifierProvider<SessionEnding, bool> sessionEndingProvider =
    NotifierProvider<SessionEnding, bool>(SessionEnding.new);
