// Pruebas de `ArtworkFallback` (bloque B1): determinismo de las iniciales
// y del índice de degradado.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/artwork.dart';

void main() {
  group('ArtworkFallback.derive', () {
    test('el mismo id siempre produce el mismo índice de degradado', () {
      final ArtworkFallback first = ArtworkFallback.derive(
        sourceId: 'artist-ac-dc',
        text: 'AC/DC',
      );
      final ArtworkFallback second = ArtworkFallback.derive(
        sourceId: 'artist-ac-dc',
        text: 'AC/DC',
      );

      expect(first.gradientIndex, second.gradientIndex);
    });

    test('ids distintos pueden producir índices distintos', () {
      final ArtworkFallback a = ArtworkFallback.derive(
        sourceId: 'artist-ac-dc',
        text: 'AC/DC',
      );
      final ArtworkFallback b = ArtworkFallback.derive(
        sourceId: 'artist-metallica',
        text: 'Metallica',
      );

      // No es una garantía matemática (podría colisionar), pero con estos
      // dos ids concretos el hash determinista debe distinguirlos.
      expect(a.gradientIndex == b.gradientIndex, isFalse);
    });

    test('las iniciales de un nombre con dos palabras son una por palabra', () {
      final ArtworkFallback fallback = ArtworkFallback.derive(
        sourceId: 'artist-guns-n-roses',
        text: 'Guns Roses',
      );

      expect(fallback.initials, 'GR');
    });

    test('las iniciales de una sola palabra usan sus dos primeras letras', () {
      final ArtworkFallback fallback = ArtworkFallback.derive(
        sourceId: 'artist-queen',
        text: 'Queen',
      );

      expect(fallback.initials, 'QU');
    });

    test(
      'las iniciales siempre están en mayúsculas y tienen máximo 2 caracteres',
      () {
        final ArtworkFallback fallback = ArtworkFallback.derive(
          sourceId: 'playlist-late-night',
          text: 'late night vibes',
        );

        expect(fallback.initials.length, lessThanOrEqualTo(2));
        expect(fallback.initials, fallback.initials.toUpperCase());
      },
    );

    test('el índice de degradado nunca es negativo', () {
      final ArtworkFallback fallback = ArtworkFallback.derive(
        sourceId: List<String>.filled(40, 'z').join(),
        text: 'Edge case',
      );

      expect(fallback.gradientIndex, greaterThanOrEqualTo(0));
    });
  });
}
