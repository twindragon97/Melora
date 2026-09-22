// Cobertura del mock (`m0-client-architecture.md` §7 y bloque B2): el mock
// debe poder mostrar todos los estados transversales que exige el
// inventario de pantallas, no solo el camino feliz.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/admin.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/mock/mock_admin.dart';
import 'package:melora_client/mock/mock_catalog.dart';
import 'package:melora_client/mock/mock_clock.dart';
import 'package:melora_client/mock/mock_lastfm.dart';
import 'package:melora_client/mock/mock_library.dart';
import 'package:melora_client/mock/mock_users.dart';

void main() {
  test('el catálogo cubre los siete valores de Availability', () {
    final Set<Availability> covered = initialGlobalAvailability.values.toSet();
    expect(covered, Availability.values.toSet());
  });

  test('existe al menos una pista liked sin audio', () {
    final Set<String> unavailableStates = <String>{};
    for (final String trackId in likedTrackIds) {
      final Availability availability =
          initialGlobalAvailability[trackId] ?? Availability.available;
      if (availability != Availability.available) {
        unavailableStates.add(trackId);
      }
    }
    expect(
      unavailableStates,
      isNotEmpty,
      reason:
          'Debe existir al menos una pista en `likedTrackIds` cuyo '
          'estado global no sea `available`.',
    );
  });

  test('existe al menos una pista cuyo único solicitante no es el usuario '
      'actual (joel)', () {
    final Iterable<MapEntry<String, Set<String>>> othersOnly =
        requestersByTrackId.entries.where(
          (MapEntry<String, Set<String>> entry) =>
              entry.value.isNotEmpty && !entry.value.contains('user-joel'),
        );
    expect(othersOnly, isNotEmpty);
  });

  test('los solicitantes se identifican con el mismo id que usa la app', () {
    // Las pantallas proyectan la privacidad con `session.user!.id`, así que
    // si el mock guardara aquí el nombre de usuario ("joel" en vez de
    // "user-joel"), nadie sería nunca solicitante de sus propias descargas y
    // las vería como ajenas en cuanto perdiera el permiso de ver la cola
    // global.
    final Set<String> knownIds = <String>{joel.id, marta.id, luis.id};
    final Set<String> requesters = <String>{
      for (final Set<String> ids in requestersByTrackId.values) ...ids,
    };

    expect(requesters, isNotEmpty);
    expect(requesters.difference(knownIds), isEmpty);
  });

  test('existen los cuatro valores de ProviderConfigState', () {
    final Set<ProviderConfigState> covered = providerStatuses
        .map((ProviderStatus p) => p.state)
        .toSet();
    expect(covered, ProviderConfigState.values.toSet());
  });

  test('existen los tres estados de invitación además de la válida '
      '(expirada, revocada, usada)', () {
    // La invitación válida: ni revocada, ni usada, ni caducada.
    expect(validInvitation.isRevoked, isFalse);
    expect(validInvitation.isUsed, isFalse);
    expect(validInvitation.expiresAt.isAfter(MockClock.now), isTrue);

    // Expirada: ni revocada ni usada, pero ya caducó.
    expect(expiredInvitation.isRevoked, isFalse);
    expect(expiredInvitation.isUsed, isFalse);
    expect(expiredInvitation.expiresAt.isBefore(MockClock.now), isTrue);

    // Revocada.
    expect(revokedInvitation.isRevoked, isTrue);

    // Usada.
    expect(usedInvitation.isUsed, isTrue);

    expect(
      invitations,
      containsAll(<Invitation>[
        validInvitation,
        expiredInvitation,
        revokedInvitation,
        usedInvitation,
      ]),
    );
  });

  test('existen los tres PersonalizationReadiness', () {
    final Set<PersonalizationReadiness> covered = lastFmStatusesByScenario
        .map((LastFmStatus status) => status.readiness)
        .toSet();
    expect(covered, PersonalizationReadiness.values.toSet());
  });

  test('existen los cuatro LastFmLinkState relevantes de la UI', () {
    final Set<LastFmLinkState> covered = lastFmStatusesByScenario
        .map((LastFmStatus status) => status.linkState)
        .toSet();
    expect(covered, LastFmLinkState.values.toSet());
  });
}
