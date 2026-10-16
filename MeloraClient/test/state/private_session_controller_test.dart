// Sesión privada local (M8 §2.5, D-170, D-172, D-173).
//
// Reloj inyectado: nada espera 6 h de verdad.

import 'dart:io';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/private_session_controller.dart';

void main() {
  late DateTime now;
  late ProviderContainer container;

  ProviderContainer buildContainer() => ProviderContainer(
    overrides: [privateSessionClockProvider.overrideWithValue(() => now)],
  );

  PrivateSessionController controllerOf(ProviderContainer c) =>
      c.read(privateSessionControllerProvider.notifier);

  setUp(() {
    now = DateTime(2026, 10, 16, 12);
    container = buildContainer();
    addTearDown(container.dispose);
  });

  test('arranca inactiva', () {
    expect(controllerOf(container).isActive, isFalse);
  });

  test('activar la deja activa y desactivar la apaga', () {
    controllerOf(container).activate();
    expect(controllerOf(container).isActive, isTrue);
    controllerOf(container).deactivate();
    expect(controllerOf(container).isActive, isFalse);
  });

  test('a las 6 h es falsa aunque el temporizador no haya disparado', () {
    controllerOf(container).activate();
    now = now.add(const Duration(hours: 5, minutes: 59));
    expect(controllerOf(container).isActive, isTrue);
    now = now.add(const Duration(minutes: 1));
    expect(controllerOf(container).isActive, isFalse);
  });

  test('reactivar a las 5 h deja otras 6 h', () {
    controllerOf(container).activate();
    now = now.add(const Duration(hours: 5));
    controllerOf(container).activate();
    now = now.add(const Duration(hours: 5, minutes: 59));
    expect(controllerOf(container).isActive, isTrue);
    now = now.add(const Duration(minutes: 1));
    expect(controllerOf(container).isActive, isFalse);
  });

  test('un controlador nuevo (app reabierta) arranca inactivo', () {
    controllerOf(container).activate();
    final ProviderContainer reopened = buildContainer();
    addTearDown(reopened.dispose);
    expect(controllerOf(reopened).isActive, isFalse);
  });

  test('invalidar el provider (cierre de sesión) la apaga', () {
    controllerOf(container).activate();
    container.invalidate(privateSessionControllerProvider);
    expect(controllerOf(container).isActive, isFalse);
  });

  test('el controlador no usa almacenamiento ni red', () {
    final String source = File(
      'lib/state/private_session_controller.dart',
    ).readAsStringSync();
    for (final String forbidden in <String>[
      'flutter_secure_storage',
      'shared_preferences',
      'dart:io',
      'TokenStore',
      'Repository',
    ]) {
      expect(source.contains(forbidden), isFalse, reason: forbidden);
    }
  });
}
