// M24c-6 C6b: la fila «Retry failed jobs» de la cola admin, con sus tres
// estados de texto (D-344, D-345 Q6) y un callback inyectado. Sin hoja ni
// repositorio: eso llega en C6c y C6d. Misma vista en móvil y en escritorio.
library;

import 'dart:ui' show Tristate;

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsData, SemanticsHandle;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/features/admin/admin_downloads_queue_view.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required int failed,
  required int retryable,
  required VoidCallback onRetryFailed,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter(
    (_) => queueJson(queueBody(failed: failed, retryable: retryable)),
  );
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(QueueSession.new),
      realtimeChannelControllerProvider.overrideWith(
        QueueChannelController.new,
      ),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: AdminDownloadsQueueView(onRetryFailed: onRetryFailed),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('fila Retry failed jobs en ${shell.name}', () {
      int taps = 0;
      void onRetry() => taps++;
      setUp(() => taps = 0);

      testWidgets('con reintentables: activa, cuenta y un toque', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          failed: 9,
          retryable: 7,
          onRetryFailed: onRetry,
        );

        expect(find.text(AppStrings.adminRetryableCount(7)), findsOneWidget);
        await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
        await tester.pump();
        expect(taps, 1);
      });

      testWidgets('fallidas sin reintentables: «Nothing to retry», inerte', (
        WidgetTester tester,
      ) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        await _pump(
          tester,
          shell: shell,
          failed: 4,
          retryable: 0,
          onRetryFailed: onRetry,
        );

        expect(find.text(AppStrings.adminNothingToRetry), findsOneWidget);
        expect(find.text(AppStrings.adminRetryableCount(0)), findsNothing);
        expect(find.text(AppStrings.adminNoFailedDownloads), findsNothing);
        // El estado desactivado se anuncia, no solo se atenúa.
        final SemanticsData data = tester
            .getSemantics(find.text(AppStrings.adminRetryFailedJobs))
            .getSemanticsData();
        expect(data.flagsCollection.isEnabled, Tristate.isFalse);

        await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
        await tester.pump();
        expect(taps, 0);
        semantics.dispose();
      });

      testWidgets('sin fallidas: «No failed downloads», inerte', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          failed: 0,
          retryable: 0,
          onRetryFailed: onRetry,
        );

        expect(find.text(AppStrings.adminNoFailedDownloads), findsOneWidget);
        expect(find.text(AppStrings.adminNothingToRetry), findsNothing);

        await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
        await tester.pump();
        expect(taps, 0);
      });
    });
  }
}
