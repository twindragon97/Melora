// D-409: las preferencias se guardan en el aparato, por usuario; antes de
// entrar vale la copia del aparato. Con un doble del almacén.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/state/session_controller.dart';

/// Contesta al instante (el real pone un `Timer` de plazo). La clave `null` es
/// la copia del aparato.
class _MemoryStore extends PreferencesStore {
  final Map<String?, String> records = <String?, String>{};
  Object? readError;
  Object? writeError;
  int writeAttempts = 0;

  @override
  Future<String?> read(String? userId) async {
    if (readError != null) throw readError!;
    return records[userId];
  }

  @override
  Future<void> write(String? userId, String json) async {
    writeAttempts++;
    if (writeError != null) throw writeError!;
    records[userId] = json;
  }
}

/// La lectura espera a que el test abra la puerta: simula un almacén lento.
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
    if (id == null) {
      // `copyWith(user: null)` conserva el usuario; cerrar sesión de verdad
      // es volver al estado inicial.
      state = const SessionState.initial();
      return;
    }
    state = state.copyWith(
      user: User(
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

ProviderContainer _container(_MemoryStore store) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SwitchableSession.new),
      preferencesStoreProvider.overrideWithValue(store),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Future<void> _settle() async {
  for (int i = 0; i < 4; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

bool _reduced(ProviderContainer container) =>
    container.read(preferencesControllerProvider)[Preference.reducedMotion]!;

void main() {
  test('arranca con los valores por defecto y alterna uno sin tocar el resto', () async {
    final ProviderContainer container = _container(_MemoryStore());
    expect(container.read(preferencesControllerProvider), defaultPreferences);
    await _settle();

    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    final Map<Preference, bool> prefs = container.read(
      preferencesControllerProvider,
    );
    expect(prefs[Preference.reducedMotion], isTrue);
    expect(prefs[Preference.gaplessPlayback], isTrue);
  });

  test('un cambio se guarda para el usuario y un controlador nuevo lo relee', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer first = _container(store);
    (first.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    first.read(preferencesControllerProvider);
    await _settle();
    first
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    await _settle();

    expect(decodePreferences(store.records['user-a']!)[Preference.reducedMotion], isTrue);

    // «Reinicio»: otro contenedor, mismo almacén.
    final ProviderContainer restarted = _container(store);
    (restarted.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    restarted.read(preferencesControllerProvider);
    await _settle();
    expect(_reduced(restarted), isTrue);
  });

  test('la cuenta B no ve las preferencias de la A', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store);
    final _SwitchableSession session =
        container.read(sessionControllerProvider.notifier)
            as _SwitchableSession;
    session.becomeUser('user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    await _settle();
    expect(_reduced(container), isTrue);

    session.becomeUser('user-b');
    await _settle();

    expect(_reduced(container), isFalse);
    expect(decodePreferences(store.records['user-a']!)[Preference.reducedMotion], isTrue);
    expect(store.records.containsKey('user-b'), isFalse);
  });

  test('sin usuario solo sobrevive el movimiento reducido: el resto vuelve a omisión', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer container = _container(store);
    final _SwitchableSession session =
        container.read(sessionControllerProvider.notifier)
            as _SwitchableSession;
    session.becomeUser('user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.gaplessPlayback);
    await _settle();

    session.becomeUser(null);
    await _settle();

    // El movimiento reducido gobierna el arranque y el inicio de sesión.
    expect(_reduced(container), isTrue);
    expect(
      container.read(preferencesControllerProvider)[Preference.gaplessPlayback],
      defaultPreferences[Preference.gaplessPlayback],
    );
  });

  test('el arranque no espera al almacén y lo leído se aplica al llegar', () async {
    final _GatedStore store = _GatedStore();
    store.records['user-a'] = encodePreferences(<Preference, bool>{
      ...defaultPreferences,
      Preference.reducedMotion: true,
    });
    final ProviderContainer container = _container(store);
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');

    // Primer fotograma: ya hay estado, neutro, con el almacén sin contestar.
    expect(container.read(preferencesControllerProvider), defaultPreferences);
    await _settle();
    expect(_reduced(container), isFalse);

    store.gate.complete();
    await _settle();
    expect(_reduced(container), isTrue);
  });

  test('un cambio hecho mientras la lectura sigue en vuelo gana y se guarda', () async {
    final _GatedStore store = _GatedStore();
    final ProviderContainer container = _container(store);
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    container.read(preferencesControllerProvider);
    await _settle();

    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    store.gate.complete();
    await _settle();

    expect(_reduced(container), isTrue);
    expect(decodePreferences(store.records['user-a']!)[Preference.reducedMotion], isTrue);
  });

  test('si la lectura falla se usan los valores por omisión y no se escribe encima', () async {
    final _MemoryStore store = _MemoryStore()..readError = StateError('rota');
    final ProviderContainer container = _container(store);
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    container.read(preferencesControllerProvider);
    await _settle();

    expect(container.read(preferencesControllerProvider), defaultPreferences);
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    await _settle();

    expect(_reduced(container), isTrue);
    expect(store.writeAttempts, 0);
  });

  test('contenido ilegible o parcial no rompe: clave a clave', () {
    expect(decodePreferences('no es json'), defaultPreferences);
    final Map<Preference, bool> partial = decodePreferences(
      '{"reducedMotion": true, "gaplessPlayback": "x"}',
    );
    expect(partial[Preference.reducedMotion], isTrue);
    expect(partial[Preference.gaplessPlayback], isTrue);
  });

  test('si la escritura falla, el cambio sigue en pantalla', () async {
    final _MemoryStore store = _MemoryStore()..writeError = StateError('rota');
    final ProviderContainer container = _container(store);
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-a');
    container.read(preferencesControllerProvider);
    await _settle();
    container
        .read(preferencesControllerProvider.notifier)
        .toggle(Preference.reducedMotion);
    await _settle();

    expect(store.writeAttempts, greaterThan(0));
    expect(_reduced(container), isTrue);
  });
}
