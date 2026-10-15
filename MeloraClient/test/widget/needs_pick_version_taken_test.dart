// C8 (M7, ADR-0020 §4.1.6 puntos 3 y 4): el 409 `version_taken_by_other_track`
// por el camino real: elegir, recibir el error, recargar, ver el mensaje.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/features/downloads/needs_pick_screen.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

MatchCandidateResponse _candidate(String videoId) {
  return MatchCandidateResponse(
    videoId: videoId,
    title: 'Titulo $videoId',
    artists: const <String>['Manu Chao'],
    albumTitle: 'Clandestino',
    durationSeconds: 185,
    isOfficialAudio: false,
    band: MatchBand.medium,
    degradations: const <String>[],
    discardReason: null,
  );
}

ResolutionResponse _dossier(String state, List<String> videoIds) {
  return ResolutionResponse(
    id: 'r1',
    trackId: 't1',
    state: state,
    targetTitle: 'Clandestino',
    candidates: <MatchCandidateResponse>[
      for (final String videoId in videoIds) _candidate(videoId),
    ],
    discarded: const <MatchCandidateResponse>[],
  );
}

/// Repositorio con guion: cada lectura del expediente saca la siguiente.
class _ScriptedRepository implements MatchingRepository {
  _ScriptedRepository({required this.reads, required this.chooseResult});

  final List<ResolutionResponse> reads;
  final ChoiceResult chooseResult;
  int readCount = 0;

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: 'r1',
      state: 'needs_choice',
      needsYourPick: true,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    final int index = readCount < reads.length ? readCount : reads.length - 1;
    readCount++;
    return ResolutionReadSuccess(reads[index]);
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => chooseResult;
}

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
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
}

Future<void> _openSheet(
  WidgetTester tester,
  _ScriptedRepository repository,
) async {
  late BuildContext pageContext;
  late WidgetRef pageRef;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        matchingRepositoryProvider.overrideWithValue(repository),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Consumer(
          builder: (BuildContext context, WidgetRef ref, Widget? _) {
            pageContext = context;
            pageRef = ref;
            // Lo que el shell dibuja como aviso, aquí como texto.
            return Scaffold(
              body: Text(
                'TOAST:${ref.watch(toastControllerProvider).message ?? ''}',
              ),
            );
          },
        ),
      ),
    ),
  );
  showNeedsPickSheet(pageContext, pageRef, 't1', variantKey: 'variant-t1');
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('409 con needs_choice: mensaje propio y expediente recargado', (
    WidgetTester tester,
  ) async {
    final _ScriptedRepository repository = _ScriptedRepository(
      reads: <ResolutionResponse>[
        _dossier('needs_choice', <String>['aaaaaaaaaaa', 'bbbbbbbbbbb']),
        _dossier('needs_choice', <String>['bbbbbbbbbbb']),
      ],
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'needs_choice',
      ),
    );
    await _openSheet(tester, repository);
    expect(find.text('Titulo aaaaaaaaaaa'), findsOneWidget);

    await tester.tap(find.text('Titulo aaaaaaaaaaa'));
    await tester.pumpAndSettle();

    expect(
      find.text('TOAST:${AppStrings.needsPickVersionTaken}'),
      findsOneWidget,
    );
    expect(repository.readCount, 2, reason: 'tras el error se recarga');
    expect(find.text('Titulo aaaaaaaaaaa'), findsNothing);
    expect(find.text('Titulo bbbbbbbbbbb'), findsOneWidget);

    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('409 con expired: elegir, recibir el error y ver su mensaje', (
    WidgetTester tester,
  ) async {
    final _ScriptedRepository repository = _ScriptedRepository(
      reads: <ResolutionResponse>[
        _dossier('needs_choice', <String>['aaaaaaaaaaa']),
      ],
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'expired',
      ),
    );
    await _openSheet(tester, repository);

    await tester.tap(find.text('Titulo aaaaaaaaaaa'));
    await tester.pumpAndSettle();

    expect(find.text('TOAST:${AppStrings.needsPickExpired}'), findsOneWidget);
    expect(
      find.text('Titulo aaaaaaaaaaa'),
      findsNothing,
      reason: 'hoja cerrada',
    );
    expect(find.text(AppStrings.needsPickNoCandidates), findsNothing);

    await tester.pump(const Duration(seconds: 3));
  });

  testWidgets('un GET que llega expired no abre la hoja vacía', (
    WidgetTester tester,
  ) async {
    final _ScriptedRepository repository = _ScriptedRepository(
      reads: <ResolutionResponse>[_dossier('expired', <String>[])],
      chooseResult: const ChoiceFailure(MatchingErrorCode.network),
    );
    await _openSheet(tester, repository);

    expect(find.text(AppStrings.needsPickNoCandidates), findsNothing);
    expect(find.text('TOAST:${AppStrings.needsPickExpired}'), findsOneWidget);

    await tester.pump(const Duration(seconds: 3));
  });
}
