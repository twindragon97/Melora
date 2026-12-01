// M30 A2b-idioma (ADR-0045): el idioma forzado es una preferencia de tres
// valores que viaja en la misma copia guardada que el modo de tema (D-409).

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/preferences_controller.dart';

class _MemoryStore extends PreferencesStore {
  final Map<String?, String> records = <String?, String>{};

  @override
  Future<String?> read(String? userId) async => records[userId];

  @override
  Future<void> write(String? userId, String json) async {
    records[userId] = json;
  }
}

ProviderContainer _container(_MemoryStore store) {
  final ProviderContainer container = ProviderContainer(
    overrides: [preferencesStoreProvider.overrideWithValue(store)],
  );
  addTearDown(container.dispose);
  return container;
}

Future<void> _settle() async {
  for (int i = 0; i < 4; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  test('sin nada guardado el idioma sigue al del sistema', () async {
    final ProviderContainer container = _container(_MemoryStore());
    container.read(preferencesControllerProvider);
    await _settle();

    expect(container.read(languageProvider), AppLanguage.system);
  });

  test('el idioma se guarda y un reinicio lo relee', () async {
    final _MemoryStore store = _MemoryStore();
    final ProviderContainer first = _container(store);
    first.read(preferencesControllerProvider);
    await _settle();
    first
        .read(preferencesControllerProvider.notifier)
        .setLanguage(AppLanguage.spanish);
    await _settle();
    expect(store.records[null], contains('"language":"spanish"'));

    final ProviderContainer second = _container(store);
    second.read(preferencesControllerProvider);
    await _settle();

    expect(second.read(languageProvider), AppLanguage.spanish);
  });

  test('un valor desconocido o ausente vale seguir al sistema', () {
    expect(decodeLanguage('{"language":"klingon"}'), AppLanguage.system);
    expect(decodeLanguage('{}'), AppLanguage.system);
    expect(decodeLanguage('no es json'), AppLanguage.system);
  });

  test(
    'cambiar el idioma no toca el modo de tema ni los interruptores',
    () async {
      final _MemoryStore store = _MemoryStore();
      final ProviderContainer container = _container(store);
      container.read(preferencesControllerProvider);
      await _settle();
      final PreferencesController controller = container.read(
        preferencesControllerProvider.notifier,
      );
      controller.setThemeMode(AppThemeMode.light);
      controller.setLanguage(AppLanguage.english);
      await _settle();

      expect(container.read(themeModeProvider), AppThemeMode.light);
      expect(container.read(languageProvider), AppLanguage.english);
      expect(decodeThemeMode(store.records[null]!), AppThemeMode.light);
    },
  );
}
