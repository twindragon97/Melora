// Aviso «Live updates paused» en Downloads (M19 C3b, D-226), en los dos
// shells: sin aviso al inicio, aparece con el canal caído más de 3 minutos y
// desaparece al volver el canal. También que la pantalla marca su visibilidad.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/sync_fallback_policy.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart';

/// Lista vacía: la prueba solo mira el aviso.
class _EmptyDownloads implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(
      items: <DownloadInfoResponse>[],
      rows: <DownloadListRow>[],
    ),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

void main() {
  final DateTime t0 = DateTime.utc(2026, 10, 21, 12);
  late ManualRealtimeScheduler scheduler;
  late DateTime now;
  late ValueNotifier<bool> screenMounted;

  setUp(() {
    screenMounted = ValueNotifier<bool>(true);
    FakeSignedInSession.userId = 'user-a';
    scheduler = ManualRealtimeScheduler();
    now = t0;
  });

  Future<ProviderContainer> pumpScreen(
    WidgetTester tester,
    MeloraShell shell,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.desktop
        ? const Size(1500, 3000)
        : const Size(800, 3000);
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          importSyncProvider.overrideWith(InertImportSync.new),
          downloadRowsRepositoryProvider.overrideWithValue(_EmptyDownloads()),
          serverDownloadsPollSchedulerProvider.overrideWithValue(
            ManualPollScheduler().call,
          ),
          realtimeChannelControllerProvider.overrideWith(
            StoppedRealtimeChannel.new,
          ),
          realtimeSchedulerProvider.overrideWithValue(scheduler.call),
          syncClockProvider.overrideWithValue(() => now),
          platformOverrideProvider.overrideWithValue(shell),
        ],
        child: MaterialApp(
          theme: shell == MeloraShell.desktop
              ? MeloraTheme.desktop()
              : MeloraTheme.mobile(),
          home: ValueListenableBuilder<bool>(
            valueListenable: screenMounted,
            builder: (BuildContext _, bool mounted, Widget? _) => Scaffold(
              body: !mounted
                  ? const SizedBox.shrink()
                  : shell == MeloraShell.desktop
                  ? const DesktopDownloadsScreen()
                  : const DownloadsScreen(),
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
    return ProviderScope.containerOf(
      tester.element(find.byType(Scaffold).first),
    );
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('Aviso de actualizaciones en ${shell.name}', () {
      testWidgets('sin aviso al inicio; sale tras 3 minutos caído y se va '
          'al volver el canal', (WidgetTester tester) async {
        final ProviderContainer container = await pumpScreen(tester, shell);
        final StoppedRealtimeChannel channel =
            container.read(realtimeChannelControllerProvider.notifier)
                as StoppedRealtimeChannel;
        final Finder note = find.text(AppStrings.liveUpdatesPaused);
        expect(note, findsNothing);

        channel.set(const RealtimeConnecting());
        await tester.pump();
        expect(note, findsNothing);

        now = t0.add(const Duration(minutes: 3, seconds: 1));
        scheduler.fireAllPending();
        await tester.pump();
        expect(note, findsOneWidget);

        channel.set(const RealtimeOpen());
        await tester.pump();
        expect(note, findsNothing);
      });

      testWidgets('la pantalla marca descargas visibles al montarse y no '
          'visibles al desmontarse', (WidgetTester tester) async {
        final ProviderContainer container = await pumpScreen(tester, shell);
        expect(container.read(downloadsVisibleProvider), isTrue);

        screenMounted.value = false;
        await tester.pump();
        await tester.pump();
        expect(container.read(downloadsVisibleProvider), isFalse);
      });
    });
  }
}
