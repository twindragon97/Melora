// B3 (revisión M2): la comparación SemVer del cliente divergía de la del
// servidor (`MeloraServer/src/melora/platform/semver.py`) -- ignoraba
// prerelease, aceptaba ceros a la izquierda y build metadata sin validar.
// Con `minimum_client_version = 1.0.0` y un cliente `1.0.0-beta`, el cliente
// se creía compatible y el servidor le habría devuelto 426 en toda ruta no
// exenta a partir de M3. Estos casos son un calco de
// `MeloraServer/tests/unit/test_semver.py`, adaptados a la firma en Dart
// (`bool`, no `bool?`: aquí "no interpretable" y "no se aplica la puerta"
// colapsan en `false`, ver el docstring de `isClientVersionTooOld`).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/semver.dart';

void main() {
  test('igual a la mínima no es demasiado vieja', () {
    expect(isClientVersionTooOld('0.1.0', '0.1.0'), isFalse);
  });

  test('estrictamente por debajo de la mínima es demasiado vieja', () {
    expect(isClientVersionTooOld('0.0.9', '0.1.0'), isTrue);
  });

  test('estrictamente por encima de la mínima no es demasiado vieja', () {
    expect(isClientVersionTooOld('0.2.0', '0.1.0'), isFalse);
  });

  test(
    'componentes de dos dígitos se comparan numéricamente, no como texto',
    () {
      // Como cadena "0.9.0" > "0.10.0" (el carácter '9' es mayor que '1'),
      // pero en SemVer 10 es mayor que 9 numéricamente.
      expect(isClientVersionTooOld('0.9.0', '0.10.0'), isTrue);
      expect(isClientVersionTooOld('0.10.0', '0.9.0'), isFalse);
    },
  );

  test('un prerelease tiene menor precedencia que la misma versión sin él', () {
    expect(isClientVersionTooOld('0.1.0-beta', '0.1.0'), isTrue);
  });

  test('una versión final satisface una mínima expresada como prerelease', () {
    expect(isClientVersionTooOld('0.1.0', '0.1.0-rc.1'), isFalse);
  });

  test(
    'los identificadores numéricos de prerelease se comparan numéricamente',
    () {
      // Léxicamente "10" < "2", numéricamente 2 < 10.
      expect(isClientVersionTooOld('0.1.0-alpha.2', '0.1.0-alpha.10'), isTrue);
      expect(isClientVersionTooOld('0.1.0-alpha.10', '0.1.0-alpha.2'), isFalse);
    },
  );

  test(
    'un identificador numérico tiene menor precedencia que uno alfanumérico',
    () {
      expect(isClientVersionTooOld('0.1.0-1', '0.1.0-alpha'), isTrue);
    },
  );

  test(
    'un conjunto de identificadores prefijo del otro tiene menor precedencia',
    () {
      // semver.org #11.4.4: 1.0.0-alpha < 1.0.0-alpha.1
      expect(isClientVersionTooOld('0.1.0-alpha', '0.1.0-alpha.1'), isTrue);
    },
  );

  test('cero a la izquierda en el núcleo se rechaza: no gatea la conexión', () {
    expect(isClientVersionTooOld('01.0.0', '1.0.0'), isFalse);
    expect(isClientVersionTooOld('1.0.0', '01.0.0'), isFalse);
  });

  test('una versión de cliente no interpretable no gatea la conexión', () {
    expect(isClientVersionTooOld('not-a-version', '0.1.0'), isFalse);
    expect(isClientVersionTooOld('', '0.1.0'), isFalse);
    expect(isClientVersionTooOld('1.2', '0.1.0'), isFalse);
  });

  test('una versión mínima no interpretable no gatea la conexión', () {
    expect(isClientVersionTooOld('0.1.0', 'not-a-version'), isFalse);
  });

  test('un SemVer realista con prerelease y build sigue siendo válido', () {
    // Guarda contra un acotado de longitud demasiado agresivo.
    expect(isClientVersionTooOld('1.2.3-beta.1+build.5', '1.2.3'), isTrue);
    expect(isClientVersionTooOld('1.2.3', '1.2.3-beta.1+build.5'), isFalse);
  });

  group(
    'un número enorme no rompe el cliente (equivalente a A1 del servidor)',
    () {
      // Revisión de seguridad de M2, A1: el servidor lanzaba `ValueError`
      // ("Exceeds the limit... for integer string conversion") con un número
      // de miles de dígitos en el `X-Melora-Client`. `int.tryParse` de Dart no
      // tiene ese problema -- devuelve `null` en vez de lanzar -- pero el tope
      // explícito de longitud es la misma defensa en profundidad que aplica
      // el servidor, y esta prueba comprueba que sigue sin romper nada, tanto
      // en tiempo como en resultado.
      final String hugeDigitString = '9' * 5000;

      test('componente enorme en el major del cliente no lanza', () {
        expect(
          () => isClientVersionTooOld('$hugeDigitString.0.0', '0.1.0'),
          returnsNormally,
        );
        expect(isClientVersionTooOld('$hugeDigitString.0.0', '0.1.0'), isFalse);
      });

      test('componente enorme en el minor del cliente no lanza', () {
        expect(isClientVersionTooOld('0.$hugeDigitString.0', '0.1.0'), isFalse);
      });

      test('componente enorme en el patch del cliente no lanza', () {
        expect(isClientVersionTooOld('0.0.$hugeDigitString', '0.1.0'), isFalse);
      });

      test('identificador de prerelease numérico enorme no lanza (y no se '
          'interpreta: supera el tope de longitud de identificador, igual que '
          'en el servidor)', () {
        expect(
          isClientVersionTooOld('0.1.0-$hugeDigitString', '0.1.0'),
          isFalse,
        );
      });

      test('componente enorme en la versión mínima del servidor no lanza', () {
        expect(isClientVersionTooOld('0.1.0', '$hugeDigitString.0.0'), isFalse);
      });
    },
  );
}
