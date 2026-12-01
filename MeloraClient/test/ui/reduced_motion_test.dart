import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/preferences_controller.dart';
import 'package:melora_client/ui/reduced_motion.dart';

/// Monta [ReducedMotionScope] sobre un widget sin Riverpod que lee
/// [isReducedMotion], como hacen casi todos los sitios reales.
Future<bool> _measure(
  WidgetTester tester, {
  required bool userPreference,
  required bool systemSetting,
}) async {
  tester.platformDispatcher.accessibilityFeaturesTestValue =
      FakeAccessibilityFeatures(disableAnimations: systemSetting);
  addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);

  bool? result;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        preferencesControllerProvider.overrideWith(
          () => _FixedPreferences(userPreference),
        ),
      ],
      child: MaterialApp(
        builder: (BuildContext context, Widget? navigator) =>
            ReducedMotionScope(child: navigator!),
        home: Builder(
          builder: (BuildContext context) {
            result = isReducedMotion(context);
            return const SizedBox();
          },
        ),
      ),
    ),
  );
  return result!;
}

class _FixedPreferences extends PreferencesController {
  _FixedPreferences(this._reducedMotion);

  final bool _reducedMotion;

  @override
  Map<Preference, bool> build() => <Preference, bool>{
    ...defaultPreferences,
    Preference.reducedMotion: _reducedMotion,
  };
}

void main() {
  testWidgets('preferencia off y sistema off: falso', (tester) async {
    expect(
      await _measure(tester, userPreference: false, systemSetting: false),
      isFalse,
    );
  });

  testWidgets('preferencia on y sistema off: verdadero', (tester) async {
    expect(
      await _measure(tester, userPreference: true, systemSetting: false),
      isTrue,
    );
  });

  testWidgets('preferencia off y sistema on: verdadero', (tester) async {
    expect(
      await _measure(tester, userPreference: false, systemSetting: true),
      isTrue,
    );
  });
}
