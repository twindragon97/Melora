// Determinismo del mock (`m0-client-architecture.md` §1.2, §7 y bloque B2):
// construir el catálogo dos veces da exactamente el mismo resultado, en el
// mismo orden, y ninguna fecha depende de `DateTime.now()`.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/mock/mock_catalog.dart';
import 'package:melora_client/mock/mock_clock.dart';

void main() {
  group('Determinismo del catálogo', () {
    test('buildCatalogTracks() da la misma lista, en el mismo orden, '
        'en cada llamada', () {
      final List<String> idsA = <String>[
        for (final track in buildCatalogTracks()) track.id,
      ];
      final List<String> idsB = <String>[
        for (final track in buildCatalogTracks()) track.id,
      ];

      expect(idsA, idsB);
      expect(idsA.length, greaterThanOrEqualTo(60));

      final List<dynamic> tracksA = buildCatalogTracks();
      final List<dynamic> tracksB = buildCatalogTracks();
      for (int i = 0; i < tracksA.length; i++) {
        expect(tracksA[i], tracksB[i]);
      }
    });

    test('buildCatalogAlbums() da la misma lista en cada llamada', () {
      expect(buildCatalogAlbums(), buildCatalogAlbums());
      expect(buildCatalogAlbums().length, 12);
    });

    test('buildCatalogArtists() da la misma lista en cada llamada', () {
      expect(buildCatalogArtists(), buildCatalogArtists());
      expect(buildCatalogArtists().length, 5);
    });

    test(
      'buildInitialGlobalAvailability() da el mismo mapa en cada llamada',
      () {
        expect(
          buildInitialGlobalAvailability(),
          buildInitialGlobalAvailability(),
        );
      },
    );

    test('las constantes de nivel superior coinciden con sus builders', () {
      expect(catalogTracks, buildCatalogTracks());
      expect(catalogAlbums, buildCatalogAlbums());
      expect(catalogArtists, buildCatalogArtists());
      expect(initialGlobalAvailability, buildInitialGlobalAvailability());
    });
  });

  group('MockClock', () {
    test('now es un instante fijo, no DateTime.now()', () {
      expect(MockClock.now, DateTime.utc(2026, 9, 16, 9, 41));
      // Dos lecturas seguidas deben ser exactamente el mismo instante: si
      // dependiera de DateTime.now() esto podría fallar por una carrera de
      // milisegundos.
      expect(MockClock.now, MockClock.now);
    });

    test('los helpers relativos se calculan contra MockClock.now', () {
      expect(
        MockClock.daysAgo(3),
        MockClock.now.subtract(const Duration(days: 3)),
      );
      expect(
        MockClock.daysFromNow(5),
        MockClock.now.add(const Duration(days: 5)),
      );
      expect(
        MockClock.hoursAgo(6),
        MockClock.now.subtract(const Duration(hours: 6)),
      );
      expect(
        MockClock.minutesAgo(12),
        MockClock.now.subtract(const Duration(minutes: 12)),
      );
    });
  });
}
