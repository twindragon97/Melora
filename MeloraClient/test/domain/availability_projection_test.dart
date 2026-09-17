// Pruebas de `projectAvailabilityForUser` (`D-83` §1, bloque B1): la tabla
// completa de los tres ejes: estado global × es solicitante × puede ver la
// cola global.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

void main() {
  group('projectAvailabilityForUser', () {
    test('available se proyecta tal cual en los cuatro cruces', () {
      for (final bool isRequester in [true, false]) {
        for (final bool canSeeQueue in [true, false]) {
          final Availability result = projectAvailabilityForUser(
            globalState: Availability.available,
            userIsRequester: isRequester,
            viewerCanSeeGlobalQueue: canSeeQueue,
          );
          expect(result, Availability.available);
        }
      }
    });

    test('notAvailable se proyecta tal cual en los cuatro cruces', () {
      for (final bool isRequester in [true, false]) {
        for (final bool canSeeQueue in [true, false]) {
          final Availability result = projectAvailabilityForUser(
            globalState: Availability.notAvailable,
            userIsRequester: isRequester,
            viewerCanSeeGlobalQueue: canSeeQueue,
          );
          expect(result, Availability.notAvailable);
        }
      }
    });

    // Caso clave de D-83: descarga ajena, sin ser solicitante y sin
    // permiso para ver la cola global -> se proyecta como notAvailable.
    const List<Availability> privacySensitiveStates = <Availability>[
      Availability.downloading,
      Availability.queued,
      Availability.matching,
      Availability.needsPick,
      Availability.failed,
    ];

    for (final Availability state in privacySensitiveStates) {
      test(
        '$state: no solicitante y sin ver la cola global -> notAvailable',
        () {
          final Availability result = projectAvailabilityForUser(
            globalState: state,
            userIsRequester: false,
            viewerCanSeeGlobalQueue: false,
          );
          expect(result, Availability.notAvailable);
        },
      );

      test('$state: solicitante -> se ve el estado real', () {
        final Availability result = projectAvailabilityForUser(
          globalState: state,
          userIsRequester: true,
          viewerCanSeeGlobalQueue: false,
        );
        expect(result, state);
      });

      test('$state: puede ver la cola global -> se ve el estado real', () {
        final Availability result = projectAvailabilityForUser(
          globalState: state,
          userIsRequester: false,
          viewerCanSeeGlobalQueue: true,
        );
        expect(result, state);
      });

      test(
        '$state: solicitante y puede ver la cola global -> se ve el estado real',
        () {
          final Availability result = projectAvailabilityForUser(
            globalState: state,
            userIsRequester: true,
            viewerCanSeeGlobalQueue: true,
          );
          expect(result, state);
        },
      );
    }
  });
}
