// M30 A2a (ADR-0045): el modo de tema es una preferencia de tres valores que
// viaja en la misma copia guardada que los interruptores (D-409).

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/state/session_controller.dart';

class _MemoryStore extends PreferencesStore {
  final Map<String?, String> records = <String?, String>{};

  @override
  Future<String?> read(String? userId) async => records[userId];

  @override
  Future<void> write(String? userId, String json) async {
    records[userId] = json;
  }
}

class _GatedStore extends _MemoryStore {
  final Completer<void> gate = Completer<void>();

  @override
  Future<String?> read(String? userId) async {
    await gate.future;
    return super.read(userId);
  }
}

class _SwitchableSession extends SessionController {
  void becomeUser(String? id) {
    state = state.copyWith(
      user: id == null
          ? null
          : User(
              id: id,
              username: id,
              displayName: id,
              email: '$id@melora.test',
              role: Role.listener,
              permissions: const <Permission>{},
              avatarArtworkId: null,
              memberSince: DateTime.utc(2026),
              trackCount: 0,
            ),
    );
  }
}

ProviderContainer _container(_MemoryStore store, {String? user}) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SwitchableSession.new),
      preferencesStoreProvider.overrideWithValue(store),
    ],
  );
  addTearDown(container.dispose);
  if (user != null) {
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser(user);
  }
  return container;
}

Future<void> _settle() async {
  for (int i = 0; i < 4; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  test('sin nada guardado el modo es oscuro', () async {
    final ProviderContainer container = _container(
      _MemoryStore(),
      user: 'user-a',
    );
    container.read(preferencesControllerProvider);
    await _settle();

    expect(container.read(themeModeProvider), AppThemeMode.dark);
  });

  test('el modo se guarda y un reinicio lo relee', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer first = _container(store, user: 'user-a');
    first.read(preferencesControllerProvider);
    await _settle();
    first
        .read(preferencesControllerProvider.notifier)
        .setThemeMode(AppThemeMode.system);
    await _settle();

    expect(first.read(themeModeProvider), AppThemeMode.system);
    expect(decodeThemeMode(store.records['user-a']!), AppThemeMode.system);

    final ProviderContainer restarted = _container(store, user: 'user-a');
    restarted.read(preferencesControllerProvider);
    await _settle();
    expect(restarted.read(themeModeProvider), AppThemeMode.system);
  });

  test('alternar un interruptor después no borra el modo guardado', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    final PreferencesController controller = container.read(
      preferencesControllerProvider.notifier,
    );
    controller.setThemeMode(AppThemeMode.light);
    await _settle();
    controller.toggle(Preference.reducedMotion);
    await _settle();

    final String stored = store.records['user-a']!;
    expect(decodeThemeMode(stored), AppThemeMode.light);
    expect(decodePreferences(stored)[Preference.reducedMotion], isTrue);
  });

  test('cambiar el modo no borra los interruptores guardados', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    final PreferencesController controller = container.read(
      preferencesControllerProvider.notifier,
    );
    controller.toggle(Preference.reducedMotion);
    controller.setThemeMode(AppThemeMode.light);
    await _settle();

    expect(
      decodePreferences(store.records['user-a']!)[Preference.reducedMotion],
      isTrue,
    );
  });

  test('un cambio hecho con la lectura en vuelo gana sobre lo leído', () async {
    final _GatedStore store = _GatedStore();
    store.records['user-a'] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.light,
    );
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .setThemeMode(AppThemeMode.system);
    store.gate.complete();
    await _settle();

    expect(container.read(themeModeProvider), AppThemeMode.system);
    expect(decodeThemeMode(store.records['user-a']!), AppThemeMode.system);
  });

  test('la cuenta B no hereda el modo de la A', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .setThemeMode(AppThemeMode.light);
    await _settle();

    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-b');
    await _settle();

    expect(container.read(themeModeProvider), AppThemeMode.dark);
    expect(decodeThemeMode(store.records['user-a']!), AppThemeMode.light);
    expect(store.records.containsKey('user-b'), isFalse);
  });

  test('un valor guardado desconocido o ilegible vale oscuro', () {
    expect(decodeThemeMode('{"themeMode":"sepia"}'), AppThemeMode.dark);
    expect(decodeThemeMode('{"themeMode":3}'), AppThemeMode.dark);
    expect(decodeThemeMode('no es json'), AppThemeMode.dark);
    expect(decodeThemeMode('{}'), AppThemeMode.dark);
  });
}
