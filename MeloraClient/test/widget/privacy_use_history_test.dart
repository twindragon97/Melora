// M23a C2: el interruptor «Use my history for recommendations» en Privacy.
// La señal aparece al instante, se revierte con marca persistente y aviso si
// el servidor falla, y es la misma pantalla en móvil y en escritorio (una sola
// ruta `/settings/privacy` en los dos routers). Repositorio falso: nada de Dio
// real dentro de `testWidgets`.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/personalization_settings_repository.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

class _ScriptedRepository implements PersonalizationSettingsRepository {
  Completer<PersonalizationSettingsResult>? pendingWrite;

  @override
  Future<PersonalizationSettingsResult> read({required String baseUrl}) async =>
      const PersonalizationSettingsSuccess(useListeningHistory: true);

  @override
  Future<PersonalizationSettingsResult> write({
    required String baseUrl,
    required bool useListeningHistory,
  }) {
    pendingWrite = Completer<PersonalizationSettingsResult>();
    return pendingWrite!.future;
  }
}

void main() {
  for (final Size size in <Size>[const Size(390, 844), const Size(1440, 900)]) {
    testWidgets('el interruptor cambia al instante y se revierte con marca '
        'si falla (${size.width.toInt()} px)', (WidgetTester tester) async {
      tester.view.physicalSize = size;
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final _ScriptedRepository repository = _ScriptedRepository();
      FakeSignedInSession.userId = 'user-a';
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            toastSchedulerProvider.overrideWithValue((_, _) {}),
            personalizationSettingsRepositoryProvider.overrideWithValue(
              repository,
            ),
          ],
          child: const MaterialApp(
            home: Scaffold(body: SettingsSectionScreen(section: 'privacy')),
          ),
        ),
      );
      await tester.pump();

      bool isOn() =>
          tester.widget<MeloraToggle>(find.byType(MeloraToggle).at(1)).value;
      expect(isOn(), isTrue);

      await tester.tap(find.text(AppStrings.privacyUseHistory));
      await tester.pump();
      // Antes de que conteste el servidor.
      expect(isOn(), isFalse);
      expect(find.text(AppStrings.privacyUseHistorySaveFailed), findsNothing);

      repository.pendingWrite!.complete(
        const PersonalizationSettingsFailure(
          PersonalizationSettingsErrorCode.rejected,
        ),
      );
      await tester.pump();

      expect(isOn(), isTrue);
      expect(find.text(AppStrings.privacyUseHistorySaveFailed), findsOneWidget);
    });
  }
}
