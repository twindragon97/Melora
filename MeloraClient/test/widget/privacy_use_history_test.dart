// M23a C2: el interruptor «Use my history for recommendations» en Privacy.
// La señal aparece al instante, se revierte con marca persistente y aviso si
// el servidor falla, y es la misma pantalla en móvil y en escritorio (una sola
// ruta `/settings/privacy` en los dos routers). Mientras el servidor no ha
// dicho su valor, el control va atenuado y no se puede pulsar. Repositorio
// falso: nada de Dio real dentro de `testWidgets`.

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

/// Cada lectura espera a que la prueba la conteste.
class _ScriptedRepository implements PersonalizationSettingsRepository {
  final List<Completer<PersonalizationSettingsResult>> reads =
      <Completer<PersonalizationSettingsResult>>[];
  Completer<PersonalizationSettingsResult>? pendingWrite;

  @override
  Future<PersonalizationSettingsResult> read({required String baseUrl}) {
    final Completer<PersonalizationSettingsResult> read =
        Completer<PersonalizationSettingsResult>();
    reads.add(read);
    return read.future;
  }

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
    final String px = '${size.width.toInt()} px';

    Future<_ScriptedRepository> openPrivacy(WidgetTester tester) async {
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
      await tester.pump();
      await tester.pump();
      await tester.pump();
      return repository;
    }

    MeloraToggle toggle(WidgetTester tester) =>
        tester.widget<MeloraToggle>(find.byType(MeloraToggle).at(1));

    testWidgets('el interruptor cambia al instante y se revierte con marca '
        'si falla ($px)', (WidgetTester tester) async {
      final _ScriptedRepository repository = await openPrivacy(tester);
      repository.reads.first.complete(
        const PersonalizationSettingsSuccess(useListeningHistory: true),
      );
      await tester.pump();
      await tester.pump();

      bool isOn() => toggle(tester).value;
      expect(isOn(), isTrue);

      await tester.tap(find.text(AppStrings.privacyUseHistory));
      await tester.pump();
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
      await tester.pump();

      expect(isOn(), isTrue);
      expect(find.text(AppStrings.privacyUseHistorySaveFailed), findsOneWidget);
    });

    testWidgets('mientras carga va atenuado y no se puede pulsar ($px)', (
      WidgetTester tester,
    ) async {
      final _ScriptedRepository repository = await openPrivacy(tester);

      expect(toggle(tester).onChanged, isNull);
      // B2: la espera se dice, sin afirmar ningún valor.
      expect(find.text(AppStrings.privacyUseHistoryLoading), findsOneWidget);
      await tester.tap(find.text(AppStrings.privacyUseHistory));
      await tester.pump();
      await tester.pump();
      expect(repository.pendingWrite, isNull, reason: 'no se escribe nada');

      repository.reads.first.complete(
        const PersonalizationSettingsSuccess(useListeningHistory: false),
      );
      await tester.pump();
      await tester.pump();
      expect(find.text(AppStrings.privacyUseHistoryLoading), findsNothing);

      expect(toggle(tester).onChanged, isNotNull);
      expect(toggle(tester).value, isFalse);
    });

    testWidgets('si la lectura falla sigue atenuado, con texto y reintento '
        '($px)', (WidgetTester tester) async {
      final _ScriptedRepository repository = await openPrivacy(tester);
      repository.reads.first.complete(
        const PersonalizationSettingsFailure(
          PersonalizationSettingsErrorCode.network,
        ),
      );
      await tester.pump();
      await tester.pump();

      expect(toggle(tester).onChanged, isNull);
      expect(find.text(AppStrings.privacyUseHistoryLoadFailed), findsOneWidget);

      await tester.tap(find.text(AppStrings.privacyUseHistoryRetry));
      await tester.pump();
      await tester.pump();
      expect(repository.reads, hasLength(2));
      expect(
        find.text(AppStrings.privacyUseHistoryLoading),
        findsOneWidget,
        reason: 'reintentando se dice, no desaparece todo',
      );
      repository.reads.last.complete(
        const PersonalizationSettingsSuccess(useListeningHistory: false),
      );
      await tester.pump();
      await tester.pump();

      expect(toggle(tester).onChanged, isNotNull);
      expect(toggle(tester).value, isFalse);
      expect(find.text(AppStrings.privacyUseHistoryLoadFailed), findsNothing);
    });
  }
}
