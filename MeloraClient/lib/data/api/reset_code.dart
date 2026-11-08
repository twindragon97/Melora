/// Código de reset de credencial (M24a-4). La app acepta el código suelto (con
/// o sin guiones) o el enlace entero `…/reset#XXXX-…`: el código es lo que va
/// tras el último `#`, o el texto entero si no hay `#`.
library;

import 'invitation_code.dart';

/// Devuelve el código canónico, o `null` si no queda nada que enviar. No fija
/// longitud: el servidor decide qué vale y responde un `auth.reset_invalid`
/// genérico.
String? normalizeResetCode(String pasted) {
  final String trimmed = pasted.trim();
  final int hash = trimmed.lastIndexOf('#');
  final String raw = hash == -1 ? trimmed : trimmed.substring(hash + 1);
  final String normalized = canonicalizeCrockford(raw);
  return normalized.isEmpty ? null : normalized;
}
