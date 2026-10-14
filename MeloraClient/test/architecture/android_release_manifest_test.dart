// `android/app/src/main/AndroidManifest.xml` es el que gobierna la build de
// release (`debug/` y `profile/` tienen el suyo propio, solo para esas
// variantes). Sin `android.permission.INTERNET` ahí, el APK de release no
// puede abrir ningún socket y la app no puede hablar con ningún servidor
// Melora, aunque `flutter run` (que usa el manifiesto de debug) nunca lo
// note. Ninguna otra prueba lee este fichero, así que esta es lo único que
// impide que el permiso desaparezca del manifiesto de release en silencio.
//
// B1 (revisión + auditoría, 9f12eb0): la versión anterior buscaba la cadena
// `android.permission.INTERNET` en el fichero entero, sin distinguir
// elemento de comentario. Eso pasaría igual de verde con el permiso
// comentado:
//
//   <!-- <uses-permission android:name="android.permission.INTERNET"/> -->
//
// que es justo el escenario probable: alguien depurando red lo comenta, o
// toca el comentario de al lado y se lleva el elemento por delante. Ahora se
// quitan primero los comentarios XML y solo entonces se exige el elemento.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

final RegExp _xmlCommentPattern = RegExp(r'<!--[\s\S]*?-->');
final RegExp _internetPermissionPattern = RegExp(
  r'<uses-permission\s+android:name="android\.permission\.INTERNET"',
);

/// Separada de la lectura de disco para poder probarla con contenido
/// sintético (los casos de abajo) sin tocar el manifiesto real.
bool _declaresInternetPermission(String manifestContent) {
  final String withoutComments = manifestContent.replaceAll(
    _xmlCommentPattern,
    '',
  );
  return _internetPermissionPattern.hasMatch(withoutComments);
}

void main() {
  test(
    'el AndroidManifest.xml principal declara android.permission.INTERNET '
    'como elemento, no solo en un comentario',
    () {
      final String manifest = File(
        'android/app/src/main/AndroidManifest.xml',
      ).readAsStringSync();

      expect(
        _declaresInternetPermission(manifest),
        isTrue,
        reason:
            'Sin este permiso, la build de release de Android no puede abrir '
            'ningún socket y la app no puede conectar con ningún servidor '
            'Melora, aunque `flutter run` (manifiesto de debug) no lo note.',
      );
    },
  );

  group('caso negativo (demuestra que la comprobación vigila el invariante)', () {
    test(
      'el permiso comentado no cuenta como declarado',
      () {
        const String withPermissionCommentedOut = '''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <!-- <uses-permission android:name="android.permission.INTERNET"/> -->
    <application android:label="melora_client">
    </application>
</manifest>
''';

        expect(
          _declaresInternetPermission(withPermissionCommentedOut),
          isFalse,
        );
      },
    );

    test(
      'un comentario que solo menciona el permiso, sin el elemento real, no '
      'cuenta como declarado',
      () {
        const String onlyMentionedInComment = '''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <!-- Aquí iría android.permission.INTERNET si hiciera falta. -->
    <application android:label="melora_client">
    </application>
</manifest>
''';

        expect(_declaresInternetPermission(onlyMentionedInComment), isFalse);
      },
    );
  });

  group('sanidad: no hay falsos positivos', () {
    test('el elemento real junto a otro comentario cuenta como declarado', () {
      const String withUnrelatedComment = '''
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <!-- Comentario de un permiso cualquiera, sin relación. -->
    <uses-permission android:name="android.permission.INTERNET"/>
</manifest>
''';

      expect(_declaresInternetPermission(withUnrelatedComment), isTrue);
    });
  });
}
