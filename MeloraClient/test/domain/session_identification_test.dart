/// D-109: distinguir una sesión de la app de una que no se identificó.
///
/// El owner encontró dos sesiones `Unknown device` / `unknown` en su lista,
/// supuso de quién eran y las cerró. Acertó -- eran de `curl`, de una auditoría
/// -- pero lo supuso, y en un servidor de verdad ese es el instinto equivocado.
///
/// El dato ya estaba guardado; lo que faltaba era que la lista lo dijera.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Session _session({required String deviceName, required String platform}) {
  return Session(
    id: 'f0a1c2d3-0000-0000-0000-000000000001',
    user: User(
      id: 'u1',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@example.invalid',
      role: Role.owner,
      permissions: const <Permission>{},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026, 9, 1),
      trackCount: 0,
    ),
    deviceName: deviceName,
    platform: platform,
    createdAt: DateTime.utc(2026, 10, 3, 11, 25),
    lastSeenAt: DateTime.utc(2026, 10, 3, 11, 25),
    isCurrent: false,
    rememberDevice: false,
  );
}

void main() {
  test('la sesión de curl de la auditoría de M5b no se identificó', () {
    // Los valores exactos que el servidor guardó el 2026-10-03 a las 11:25.
    final Session suya = _session(
      deviceName: 'Unknown device',
      platform: 'unknown',
    );

    expect(suya.identifiedItself, isFalse);
  });

  test('las dos sesiones reales del owner sí se identificaron', () {
    expect(
      _session(deviceName: 'Windows PC', platform: 'windows').identifiedItself,
      isTrue,
    );
    expect(
      _session(
        deviceName: 'Android device',
        platform: 'android',
      ).identifiedItself,
      isTrue,
    );
  });

  test('hacen falta las dos ausencias, no una', () {
    // Un cliente futuro que declare su plataforma pero no se ponga nombre, o
    // al revés, **sí** se identificó: dijo algo. Tratarlo como anónimo
    // marcaría de sospechosa una app legítima, que es el fallo contrario y
    // mucho peor -- enseñaría al owner a ignorar el aviso.
    expect(
      _session(deviceName: 'Unknown device', platform: 'android')
          .identifiedItself,
      isTrue,
    );
    expect(
      _session(deviceName: 'Mi cacharro', platform: 'unknown').identifiedItself,
      isTrue,
    );
  });

  test('el texto dice que no se identificó, no que no fuera la app', () {
    final String subtitulo = AppStrings.accountSessionUnidentifiedSub(
      const Duration(days: 1),
    );

    // La diferencia no es de estilo. Un cliente de Melora en una plataforma sin
    // nombre mandaría exactamente lo mismo que `curl`, y con lo que se guarda
    // hoy no se pueden distinguir. Afirmar «no fue la app» sería mentir en un
    // caso que todavía no existe, y las afirmaciones que el código no sostiene
    // ya han costado tres hallazgos en este proyecto.
    expect(subtitulo, contains('yesterday'));
    expect(subtitulo.toLowerCase(), isNot(contains('app')));
    expect(AppStrings.accountSessionUnidentified.toLowerCase(), isNot(contains('app')));
  });

  test('«cuánto hace» dice lo mismo en las dos filas', () {
    // Extraer la escalera de `accountSessionSub` fue lo que evitó dos formas de
    // decir «ayer» según qué fila la pintara.
    const Duration ayer = Duration(days: 1);

    expect(
      AppStrings.accountSessionSub('windows', ayer),
      contains(AppStrings.accountSessionWhen(ayer)),
    );
    expect(
      AppStrings.accountSessionUnidentifiedSub(ayer),
      contains(AppStrings.accountSessionWhen(ayer)),
    );
  });
}
