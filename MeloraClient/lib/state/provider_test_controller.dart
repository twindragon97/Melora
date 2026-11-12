/// Estado del botón «Test» de la pantalla Providers (M24b C4, marco 05/D05).
///
/// Vive solo mientras la pantalla está montada: el resultado y «Last checked»
/// son de la sesión del cliente y no se persisten (D-359.3). Un fallo se queda
/// hasta el siguiente Test o hasta salir de la pantalla.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_providers_repository.dart';
import 'admin_providers_provider.dart';
import 'session_controller.dart';

/// Cada cuánto baja la cuenta atrás tras un 429.
const Duration providerTestCooldownTick = Duration(seconds: 1);

class ProviderTestEntry {
  const ProviderTestEntry({
    this.isTesting = false,
    this.outcome,
    this.lastCheckedAt,
    this.cooldownSeconds = 0,
  });

  final bool isTesting;

  /// Lo último que se enseña en la fila: un veredicto o «Couldn't reach
  /// Melora». Un 429 no lo cambia: el resultado anterior sigue siendo válido.
  final ProviderTestOutcome? outcome;
  final DateTime? lastCheckedAt;
  final int cooldownSeconds;

  bool get isCoolingDown => cooldownSeconds > 0;
}

class ProviderTestController
    extends Notifier<Map<ProviderKind, ProviderTestEntry>> {
  final Map<ProviderKind, Timer> _cooldownTimers = <ProviderKind, Timer>{};

  @override
  Map<ProviderKind, ProviderTestEntry> build() {
    ref.onDispose(() {
      for (final Timer timer in _cooldownTimers.values) {
        timer.cancel();
      }
    });
    return const <ProviderKind, ProviderTestEntry>{};
  }

  ProviderTestEntry _entryOf(ProviderKind kind) =>
      state[kind] ?? const ProviderTestEntry();

  void _put(ProviderKind kind, ProviderTestEntry entry) {
    state = <ProviderKind, ProviderTestEntry>{...state, kind: entry};
  }

  /// Lanza el Test. El estado «probando» se pone antes del primer `await`, así
  /// que la fila cambia en el siguiente fotograma; un segundo toque mientras
  /// tanto (o durante la cuenta atrás) se ignora. Devuelve el resultado para
  /// que quien llama lo anuncie, o `null` si no se hizo nada.
  Future<ProviderTestOutcome?> run(ProviderKind kind) async {
    final ProviderTestEntry before = _entryOf(kind);
    if (before.isTesting || before.isCoolingDown) {
      return null;
    }
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return null;
    }
    _put(
      kind,
      ProviderTestEntry(
        isTesting: true,
        outcome: before.outcome,
        lastCheckedAt: before.lastCheckedAt,
      ),
    );
    final ProviderTestOutcome outcome = await ref
        .read(adminProvidersRepositoryProvider)
        .testProvider(baseUrl: baseUrl, kind: kind);
    if (!ref.mounted) {
      return outcome;
    }
    final ProviderTestEntry current = _entryOf(kind);
    switch (outcome) {
      case ProviderTestCoolingDown(:final int retryAfterSeconds):
        _put(
          kind,
          ProviderTestEntry(
            outcome: current.outcome,
            lastCheckedAt: current.lastCheckedAt,
            cooldownSeconds: retryAfterSeconds,
          ),
        );
        _startCooldown(kind);
      case ProviderTestDone():
        _put(
          kind,
          ProviderTestEntry(outcome: outcome, lastCheckedAt: DateTime.now()),
        );
        // Un Test fallido o no ejecutado puede haber escrito en la puerta de
        // Last.fm: se relee para que el chip lo refleje.
        if (outcome.verdict != ProviderTestVerdict.ok) {
          ref.invalidate(adminProvidersProvider);
        }
      case ProviderTestUnreachable() || ProviderTestForbidden():
        _put(
          kind,
          ProviderTestEntry(
            outcome: outcome,
            lastCheckedAt: current.lastCheckedAt,
          ),
        );
    }
    return outcome;
  }

  void _startCooldown(ProviderKind kind) {
    _cooldownTimers[kind]?.cancel();
    _cooldownTimers[kind] = Timer.periodic(providerTestCooldownTick, (
      Timer timer,
    ) {
      final ProviderTestEntry current = _entryOf(kind);
      final int remaining = current.cooldownSeconds - 1;
      if (remaining <= 0) {
        timer.cancel();
        _cooldownTimers.remove(kind);
      }
      _put(
        kind,
        ProviderTestEntry(
          outcome: current.outcome,
          lastCheckedAt: current.lastCheckedAt,
          cooldownSeconds: remaining < 0 ? 0 : remaining,
        ),
      );
    });
  }
}

final providerTestControllerProvider =
    NotifierProvider.autoDispose<
      ProviderTestController,
      Map<ProviderKind, ProviderTestEntry>
    >(ProviderTestController.new);
