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
  test('sin nada guardado el modo es el de omisión, que es automático', () async {
    final ProviderContainer container = _container(
      _MemoryStore(),
      user: 'user-a',
    );
    container.read(preferencesControllerProvider);
    await _settle();

    expect(container.read(themeModeProvider), defaultThemeMode);
    expect(defaultThemeMode, AppThemeMode.system);
  });

  test('una cuenta sin valor guardado hereda el aparato, lo escribe y no salta al reiniciar', () async {
    final _MemoryStore store = _MemoryStore();
    store.records[null] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.light,
    );
    final ProviderContainer first = _container(store, user: 'user-a');
    first.read(preferencesControllerProvider);
    await _settle();

    expect(first.read(themeModeProvider), AppThemeMode.light);
    expect(decodeThemeMode(store.records['user-a']!), AppThemeMode.light);
    expect(decodeThemeMode(store.records[null]!), AppThemeMode.light);

    final ProviderContainer restarted = _container(store);
    final List<AppThemeMode> seen = <AppThemeMode>[];
    restarted.listen<AppThemeMode>(
      themeModeProvider,
      (AppThemeMode? _, AppThemeMode next) => seen.add(next),
    );
    restarted.read(preferencesControllerProvider);
    await _settle();
    (restarted.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    await _settle();

    expect(restarted.read(themeModeProvider), AppThemeMode.light);
    expect(seen, isNot(contains(AppThemeMode.system)));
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

  test('la cuenta B, sin valor propio, hereda el modo que el aparato mostraba (el de A) y lo escribe como suyo', () async {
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

    expect(container.read(themeModeProvider), AppThemeMode.light);
    expect(decodeThemeMode(store.records['user-a']!), AppThemeMode.light);
    expect(decodeThemeMode(store.records['user-b']!), AppThemeMode.light);
  });

  test('al reanudar la sesión con tema claro el tema nunca vale oscuro', () async {
    final _MemoryStore store = _MemoryStore();
    store.records[null] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.light,
    );
    store.records['user-a'] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.light,
    );
    final ProviderContainer container = _container(store);
    final List<AppThemeMode> seen = <AppThemeMode>[];
    container.listen<AppThemeMode>(
      themeModeProvider,
      (AppThemeMode? _, AppThemeMode next) => seen.add(next),
    );
    container.read(preferencesControllerProvider);
    await _settle();
    expect(container.read(themeModeProvider), AppThemeMode.light);
    seen.clear();

    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    await _settle();

    expect(container.read(themeModeProvider), AppThemeMode.light);
    expect(seen, isNot(contains(AppThemeMode.dark)));
  });

  test('una cuenta con valor propio refresca la copia del aparato y el siguiente arranque no muestra el de otro', () async {
    final _MemoryStore store = _MemoryStore();
    // A tiene su clave (claro); la copia del aparato es la que dejó B (oscuro).
    store.records['user-a'] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.light,
    );
    store.records[null] = encodePreferences(
      defaultPreferences,
      themeMode: AppThemeMode.dark,
    );
    final ProviderContainer first = _container(store, user: 'user-a');
    first.read(preferencesControllerProvider);
    await _settle();

    expect(first.read(themeModeProvider), AppThemeMode.light);
    expect(decodeThemeMode(store.records[null]!), AppThemeMode.light);

    final ProviderContainer restarted = _container(store);
    final List<AppThemeMode> seen = <AppThemeMode>[];
    restarted.listen<AppThemeMode>(
      themeModeProvider,
      (AppThemeMode? _, AppThemeMode next) => seen.add(next),
    );
    restarted.read(preferencesControllerProvider);
    await _settle();
    (restarted.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    await _settle();

    expect(restarted.read(themeModeProvider), AppThemeMode.light);
    expect(seen, isNot(contains(AppThemeMode.dark)));
  });

  test('el usuario nuevo sin valor guardado hereda el tema del aparato', () async {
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

    expect(container.read(themeModeProvider), AppThemeMode.light);
  });

  test('al reanudar la sesión con movimiento reducido encendido nunca vale apagado', () async {
    final _MemoryStore store = _MemoryStore();
    final String reduced = encodePreferences(<Preference, bool>{
      ...defaultPreferences,
      Preference.reducedMotion: true,
    });
    store.records[null] = reduced;
    store.records['user-a'] = reduced;
    final ProviderContainer container = _container(store);
    final List<bool> seen = <bool>[];
    container.listen<Map<Preference, bool>>(
      preferencesControllerProvider,
      (Map<Preference, bool>? _, Map<Preference, bool> next) =>
          seen.add(next[Preference.reducedMotion]!),
    );
    container.read(preferencesControllerProvider);
    await _settle();
    expect(
      container.read(preferencesControllerProvider)[Preference.reducedMotion],
      isTrue,
    );
    seen.clear();

    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    await _settle();

    expect(
      container.read(preferencesControllerProvider)[Preference.reducedMotion],
      isTrue,
    );
    expect(seen, isNot(contains(false)));
  });

  test('el usuario nuevo sin valor guardado hereda el movimiento reducido del aparato', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    await _settle();

    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-b');
    await _settle();

    expect(
      container.read(preferencesControllerProvider)[Preference.reducedMotion],
      isTrue,
    );
  });

  test('la copia del aparato guarda tema, idioma y movimiento reducido, no el resto', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store, user: 'user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    final PreferencesController controller = container.read(
      preferencesControllerProvider.notifier,
    );
    const List<Preference> userOnly = <Preference>[
      Preference.gaplessPlayback,
      Preference.notifyDownloadFinished,
      Preference.notifyServerProblems,
    ];
    controller.toggle(Preference.reducedMotion);
    for (final Preference preference in userOnly) {
      controller.toggle(preference);
    }
    controller.setThemeMode(AppThemeMode.light);
    controller.setLanguage(AppLanguage.spanish);
    await _settle();

    final String device = store.records[null]!;
    expect(decodeThemeMode(device), AppThemeMode.light);
    expect(decodeLanguage(device), AppLanguage.spanish);
    final Map<Preference, bool> devicePrefs = decodePreferences(device);
    expect(devicePrefs[Preference.reducedMotion], isTrue);
    for (final Preference preference in userOnly) {
      expect(devicePrefs[preference], defaultPreferences[preference]);
    }
    // La clave del usuario sigue guardando todos.
    final Map<Preference, bool> userPrefs = decodePreferences(
      store.records['user-a']!,
    );
    expect(userPrefs[Preference.reducedMotion], isTrue);
    for (final Preference preference in userOnly) {
      expect(userPrefs[preference], !defaultPreferences[preference]!);
    }
  });

  test('un valor guardado desconocido o ilegible vale el de omisión', () {
    expect(decodeThemeMode('{"themeMode":"sepia"}'), defaultThemeMode);
    expect(decodeThemeMode('{"themeMode":3}'), defaultThemeMode);
    expect(decodeThemeMode('no es json'), defaultThemeMode);
    expect(decodeThemeMode('{}'), defaultThemeMode);
  });
}
