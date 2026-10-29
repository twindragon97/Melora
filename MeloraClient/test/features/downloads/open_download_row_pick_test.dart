// M20 CF6 (M2): al elegir versión en una fila de Descargas, sólo la fila con
// job (M12) pide la descarga; la del expediente de importación (sin job) deja
// que la resuelva el servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/downloads/download_row_support.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _StubMatching implements MatchingRepository {
  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => const ResolutionReadSuccess(
    ResolutionResponse(
      id: 'r1',
      trackId: 't1',
      state: 'needs_choice',
      targetTitle: 'Clandestino',
      candidates: <MatchCandidateResponse>[
        MatchCandidateResponse(
          videoId: 'aaaaaaaaaaa',
          title: 'Clandestino',
          artists: <String>['Manu Chao'],
          albumTitle: 'Clandestino',
          durationSeconds: 185,
          isOfficialAudio: false,
          band: MatchBand.medium,
          degradations: <String>[],
          discardReason: null,
        ),
      ],
      discarded: <MatchCandidateResponse>[],
    ),
  );

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceSuccess(
    ChoiceResponse(state: 'resolved_manual', identityConfirmed: true),
  );

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _RecordingDownloads implements DownloadsRepository {
  int requests = 0;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    requests++;
    return const RequestDownloadFailure(DownloadsErrorCode.network);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _SessionWithServer extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
  );
}

/// Forma del contrato: una fila con `resolution_id` nunca trae `job_id`.
DownloadListRow _row({required String? trackId, required String? variantKey}) =>
    DownloadListRow.fromJson(<String, dynamic>{
      'job_id': null,
      'track_id': trackId,
      'variant_key': variantKey,
      'state': 'needs_pick',
      'row_state': 'needs_pick',
      'resolution_id': 'r1',
    });

void main() {
  Future<({ProviderContainer container, _RecordingDownloads downloads})> pick(
    WidgetTester tester,
    DownloadListRow row,
  ) async {
    final _RecordingDownloads downloads = _RecordingDownloads();
    late BuildContext pageContext;
    late WidgetRef pageRef;
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          matchingRepositoryProvider.overrideWithValue(_StubMatching()),
          downloadsRepositoryProvider.overrideWithValue(downloads),
          sessionControllerProvider.overrideWith(_SessionWithServer.new),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Consumer(
            builder: (BuildContext context, WidgetRef ref, Widget? _) {
              pageContext = context;
              pageRef = ref;
              return const Scaffold(body: Text('PAGE'));
            },
          ),
        ),
      ),
    );
    // La pantalla de Descargas mantiene vivo este proveedor (autoDispose).
    ProviderScope.containerOf(
      pageContext,
    ).listen(serverDownloadsProvider, (_, _) {});
    openDownloadRowPick(pageContext, pageRef, row);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Clandestino').last);
    await tester.pumpAndSettle();
    return (
      container: ProviderScope.containerOf(pageContext),
      downloads: downloads,
    );
  }

  testWidgets('pick M12 (con pista, sin job): elegir pide la descarga', (
    WidgetTester tester,
  ) async {
    final result = await pick(tester, _row(trackId: 't', variantKey: 'v'));
    expect(result.downloads.requests, 1);
  });

  testWidgets('ítem de lote M15 en needs pick: elegir pide la descarga', (
    WidgetTester tester,
  ) async {
    final result = await pick(tester, _row(trackId: 't', variantKey: 'v'));
    expect(result.downloads.requests, 1);
  });

  testWidgets('pick de importación (sin pista): elegir no pide descarga', (
    WidgetTester tester,
  ) async {
    final result = await pick(tester, _row(trackId: null, variantKey: null));
    expect(result.downloads.requests, 0);
    expect(
      result.container.read(toastControllerProvider).message,
      AppStrings.needsPickChosenByServer,
    );
  });
}
