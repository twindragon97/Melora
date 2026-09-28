/// Generación del identificador de aparato (D-96, M5 §6).
///
/// Un valor aleatorio de 128 bits de un CSPRNG. **No se deriva de nada del
/// dispositivo**: no es la dirección MAC, ni el número de serie, ni una
/// huella del hardware. Sirve para una sola cosa -- que el servidor
/// reconozca "este es el mismo aparato del mismo usuario" y cierre la sesión
/// anterior -- y no sirve para rastrear a nadie fuera de Melora.
///
/// Se puede tirar reinstalando la app, y perderlo no tiene consecuencias:
/// el aparato pasa a contar como uno nuevo.
library;

import 'dart:convert';
import 'dart:math';

/// 128 bits: suficiente para que dos instalaciones no coincidan jamás por
/// accidente, sin ser un identificador tan largo que invite a usarlo para
/// otra cosa.
const int _deviceIdBytes = 16;

String generateDeviceId() {
  final Random random = Random.secure();
  final List<int> bytes = List<int>.generate(
    _deviceIdBytes,
    (_) => random.nextInt(256),
  );
  // base64url sin relleno, como el resto de identificadores opacos del
  // proyecto (los tokens del servidor usan la misma forma).
  return base64Url.encode(bytes).replaceAll('=', '');
}
