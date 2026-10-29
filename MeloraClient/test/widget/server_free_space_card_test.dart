// Tarjeta «Server free space» de Downloads de escritorio (M16 C3, spec §2):
// solo con `server.status.read`, «—» sin dato, refresco cada 30 s mientras la
// pantalla está montada.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

class _EmptyDownloads
    implements
        DownloadRowsRepository,
        DownloadsRepository,
        DownloadRetryRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(
      items: <DownloadInfoResponse>[],
      rows: <DownloadListRow>[],
      version: null,
    ),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw StateError('esta prueba no usa ${invocation.memberName}');
}

class _FakeStorage implements ServerStorageRepository {
  int requests = 0;
  int? freeBytes = 812 * 1000 * 1000 * 1000;
  bool fail = false;

  @override
  Future<ServerStorageReading?> fetchStorage({required String baseUrl}) async {
    requests++;
    final int? free = freeBytes;
    if (fail || free == null) {
      return null;
    }
    return ServerStorageReading(freeBytes: free);
  }
}

class _OwnerSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.serverStatusRead},
  );
}

void main() {
  late _FakeStorage storage;
  final String freeLabel = AppStrings.downloadsServerFreeSpaceLabel
      .toUpperCase();

  setUp(() {
    storage = _FakeStorage();
    FakeSignedInSession.userId = 'user-a';
  });

  Future<void> pumpScreen(
    WidgetTester tester, {
    required bool isOwner,
    bool showScreen = true,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1500, 3000);
    addTearDown(tester.view.reset);
    final _EmptyDownloads downloads = _EmptyDownloads();
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          if (isOwner)
            sessionControllerProvider.overrideWith(_OwnerSession.new)
          else
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          importSyncProvider.overrideWith(InertImportSync.new),
          downloadRowsRepositoryProvider.overrideWithValue(downloads),
          downloadsRepositoryProvider.overrideWithValue(downloads),
          downloadRetryRepositoryProvider.overrideWithValue(downloads),
          serverStorageRepositoryProvider.overrideWithValue(storage),
          serverDownloadsPollSchedulerProvider.overrideWithValue(
            ManualPollScheduler().call,
          ),
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          realtimeChannelControllerProvider.overrideWith(
            StoppedRealtimeChannel.new,
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const Scaffold(body: DesktopDownloadsScreen()),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
  }

  Future<void> leaveScreen(WidgetTester tester) async {
    await tester.pumpWidget(
      const MaterialApp(home: Scaffold(body: SizedBox())),
    );
  }

  testWidgets('el Owner ve la tarjeta con el espacio libre', (tester) async {
    await pumpScreen(tester, isOwner: true);

    expect(find.text(freeLabel), findsOneWidget);
    expect(find.text('812 GB'), findsOneWidget);
    expect(storage.requests, 1);
  });

  testWidgets('un Listener no ve la tarjeta ni se hace ninguna petición', (
    tester,
  ) async {
    await pumpScreen(tester, isOwner: false);
    await tester.pump(const Duration(seconds: 61));

    expect(find.text(freeLabel), findsNothing);
    expect(storage.requests, 0);
  });

  testWidgets('con error enseña guion y sin aviso', (tester) async {
    storage.fail = true;
    await pumpScreen(tester, isOwner: true);

    expect(find.text(freeLabel), findsOneWidget);
    expect(find.text(AppStrings.downloadsSpeedNone), findsWidgets);
    expect(find.text('812 GB'), findsNothing);
    expect(find.text(AppStrings.downloadsRefreshError), findsNothing);
  });

  testWidgets('refresca cada 30 s y deja de pedir al salir de la pantalla', (
    tester,
  ) async {
    await pumpScreen(tester, isOwner: true);
    expect(storage.requests, 1);

    await tester.pump(const Duration(seconds: 29));
    expect(storage.requests, 1);

    storage.freeBytes = 500 * 1000 * 1000 * 1000;
    await tester.pump(const Duration(seconds: 1));
    expect(storage.requests, 2);
    await tester.pump();
    expect(find.text('500 GB'), findsOneWidget);

    await leaveScreen(tester);
    await tester.pump(const Duration(seconds: 90));
    expect(storage.requests, 2);
  });
}
