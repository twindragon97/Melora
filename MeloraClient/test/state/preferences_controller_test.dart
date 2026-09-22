import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/preferences_controller.dart';

void main() {
  test(
    'arranca con los valores por defecto y alterna uno sin tocar el resto',
    () {
      final ProviderContainer container = ProviderContainer();
      addTearDown(container.dispose);

      expect(container.read(preferencesControllerProvider), defaultPreferences);

      container
          .read(preferencesControllerProvider.notifier)
          .toggle(Preference.reducedMotion);
      final Map<Preference, bool> prefs = container.read(
        preferencesControllerProvider,
      );
      expect(prefs[Preference.reducedMotion], isTrue);
      expect(prefs[Preference.gaplessPlayback], isTrue);
    },
  );
}
