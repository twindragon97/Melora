/// Estado de los proveedores de la instancia (`GET /admin/providers`) y el
/// chip que el cliente calcula con él.
///
/// El servidor no manda el chip: lo decide esta tabla. El provider se relee al
/// abrir, al reintentar y cada 30 s mientras la pantalla está visible;
/// no hay empuje en tiempo real.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_providers_repository.dart';
import 'session_controller.dart';

enum ProviderChip {
  working,
  slowedDown,
  requiresUpdate,
  havingProblems,
  notConfigured,
  authError,
  suspended,
  rateLimited,
  proRequired,
  configured,
  noData,
}

/// Los chips que no cuentan como «necesita atención» en el hub.
const Set<ProviderChip> _quietChips = <ProviderChip>{
  ProviderChip.working,
  ProviderChip.configured,
  ProviderChip.notConfigured,
  ProviderChip.noData,
};

/// Una clase de fallo cuenta si es posterior al último éxito, o si no hubo
/// ninguno.
bool _isAfterLastSuccess(ProviderReport report) {
  final ProviderLastFailure? failure = report.lastFailure;
  if (failure == null) {
    return false;
  }
  final DateTime? success = report.lastSuccessAt;
  return success == null || failure.at.isAfter(success);
}

/// Tabla de verdad del chip, evaluada en orden.
ProviderChip providerChip(ProviderReport report) {
  switch (report.kind) {
    case ProviderKind.youtubeMusic:
      if (report.brakeUntil != null) {
        return ProviderChip.slowedDown;
      }
      if (!_isAfterLastSuccess(report)) {
        return ProviderChip.working;
      }
      return report.lastFailure!.failureClass == 'upstream_changed'
          ? ProviderChip.requiresUpdate
          : ProviderChip.havingProblems;
    case ProviderKind.spotifyImport:
      if (!_isAfterLastSuccess(report)) {
        return ProviderChip.working;
      }
      return report.lastFailure!.failureClass == 'provider_changed'
          ? ProviderChip.requiresUpdate
          : ProviderChip.havingProblems;
    case ProviderKind.lastfm:
      if (!report.isConfigured) {
        return ProviderChip.notConfigured;
      }
      if (report.stopReason == 'invalid_key' ||
          report.stopReason == 'bad_signature') {
        return ProviderChip.authError;
      }
      if (report.stopReason == 'suspended') {
        return ProviderChip.suspended;
      }
      if (report.rateLimitedUntil != null) {
        return ProviderChip.rateLimited;
      }
      if (report.proRequiredSince != null) {
        return ProviderChip.proRequired;
      }
      return ProviderChip.configured;
    case ProviderKind.listenbrainz:
      // ListenBrainz no llega como `ProviderReport`: su chip sale de
      // `listenbrainzChip`.
      return ProviderChip.working;
  }
}

/// Alguna capacidad con fallos manda; sin ninguna medida aún, «sin datos».
ProviderChip listenbrainzChip(ListenbrainzReport report) {
  final Iterable<ListenbrainzCapabilityState> states = report.capabilities.map(
    (ListenbrainzCapability capability) => capability.state,
  );
  if (states.contains(ListenbrainzCapabilityState.failing)) {
    return ProviderChip.havingProblems;
  }
  if (states.every(
    (ListenbrainzCapabilityState state) =>
        state == ListenbrainzCapabilityState.unknown,
  )) {
    return ProviderChip.noData;
  }
  return ProviderChip.working;
}

/// Cuántos proveedores piden atención, ListenBrainz incluido: los que no están
/// en Working, Configured, Not configured ni No data. «No data» es un estado
/// tranquilo (aún no hay nada que medir), no cuenta como aviso.
int providersNeedingAttention(
  List<ProviderReport> reports, {
  ListenbrainzReport? listenbrainz,
}) {
  final int listed = reports
      .where(
        (ProviderReport report) => !_quietChips.contains(providerChip(report)),
      )
      .length;
  final bool listenbrainzNeedsAttention =
      listenbrainz != null &&
      !_quietChips.contains(listenbrainzChip(listenbrainz));
  return listenbrainzNeedsAttention ? listed + 1 : listed;
}

final FutureProvider<AdminProvidersResult> adminProvidersProvider =
    FutureProvider.autoDispose<AdminProvidersResult>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      // El usuario también cuenta: una respuesta pedida por la cuenta anterior
      // no debe llegar a la pantalla de la siguiente.
      ref.watch(
        sessionControllerProvider.select((SessionState s) => s.user?.id),
      );
      if (baseUrl == null) {
        return const AdminProvidersFailure();
      }
      return ref
          .watch(adminProvidersRepositoryProvider)
          .fetchProviders(baseUrl: baseUrl);
    });
