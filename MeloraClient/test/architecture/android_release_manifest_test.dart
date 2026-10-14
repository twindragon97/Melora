// `android/app/src/main/AndroidManifest.xml` es el que gobierna la build de
// release (`debug/` y `profile/` tienen el suyo propio, solo para esas
// variantes). Sin `android.permission.INTERNET` ahí, el APK de release no
// puede abrir ningún socket y la app no puede hablar con ningún servidor
// Melora, aunque `flutter run` (que usa el manifiesto de debug) nunca lo
// note. Ninguna otra prueba lee este fichero, así que esta es lo único que
// impide que el permiso desaparezca del manifiesto de release en silencio.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test(
    'el AndroidManifest.xml principal declara android.permission.INTERNET',
    () {
      final String manifest = File(
        'android/app/src/main/AndroidManifest.xml',
      ).readAsStringSync();

      expect(
        manifest,
        contains('android.permission.INTERNET'),
        reason:
            'Sin este permiso, la build de release de Android no puede abrir '
            'ningún socket y la app no puede conectar con ningún servidor '
            'Melora, aunque `flutter run` (manifiesto de debug) no lo note.',
      );
    },
  );
}
