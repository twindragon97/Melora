// Regresión: pulsar «Show N rejected versions» no hacía nada.
//
// Lo encontró el owner probando la app. `showMeloraSheet` recibe una **lista de
// widgets ya construida**, y `_pickBody` se evaluaba una sola vez al abrirla:
// el `ref.watch` de dentro no reconstruía nada, así que el estado cambiaba y la
// pantalla no se enteraba.
//
// `needs_pick_controller_test.dart` ya comprobaba que `toggleDiscarded` cambia
// el estado —y lo cambiaba—, pero nadie comprobaba que la pantalla reaccionara.
// Quinta vez en esta sesión que el fallo está en la junta entre dos capas que
// por separado sí están probadas, y la quinta que lo encuentra ejecutar.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/features/downloads/needs_pick_screen.dart';
import 'package:melora_client/state/needs_pick_controller.dart';

class _StubRepository implements MatchingRepository {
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
  }) async => ResolutionReadSuccess(
    ResolutionResponse(
      id: 'r1',
      trackId: 't1',
      state: 'needs_choice',
      targetTitle: 'Clandestino',
      candidates: <MatchCandidateResponse>[
        _candidate(videoId: 'aaaaaaaaaaa', title: 'Clandestino'),
      ],
      discarded: <MatchCandidateResponse>[
        _candidate(
          videoId: 'ddddddddddd',
          title: 'Clandestino en directo',
          discardReason: 'title_mismatch',
        ),
      ],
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
}

MatchCandidateResponse _candidate({
  required String videoId,
  required String title,
  String? discardReason,
}) {
  return MatchCandidateResponse(
    videoId: videoId,
    title: title,
    artists: const <String>['Manu Chao'],
    albumTitle: 'Clandestino',
    durationSeconds: 185,
    isOfficialAudio: false,
    band: MatchBand.medium,
    degradations: const <String>['not_official_audio'],
    discardReason: discardReason,
  );
}

/// El expediente ya cargado, para que la prueba sea sobre la pantalla y no
/// sobre la red.
class _LoadedController extends NeedsPickController {
  @override
  NeedsPickState build() {
    return const NeedsPickState.initial().copyWith(
      status: NeedsPickStatus.needsChoice,
      trackId: 't1',
      resolutionId: 'r1',
      targetTitle: 'Clandestino',
      candidates: <MatchCandidateResponse>[
        _candidate(videoId: 'aaaaaaaaaaa', title: 'Clandestino'),
      ],
      discarded: <MatchCandidateResponse>[
        _candidate(
          videoId: 'ddddddddddd',
          title: 'Clandestino en directo',
          discardReason: 'title_mismatch',
        ),
      ],
    );
  }
}

void main() {
  testWidgets('el desplegable de descartadas se abre al pulsarlo', (
    WidgetTester tester,
  ) async {
    late BuildContext pageContext;
    late WidgetRef pageRef;

    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          matchingRepositoryProvider.overrideWithValue(_StubRepository()),
          needsPickControllerProvider.overrideWith(_LoadedController.new),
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

    showNeedsPickSheet(pageContext, pageRef, 't1', variantKey: 'variant-t1');
    await tester.pumpAndSettle();

    // Con una sola candidata, el título no dice «varias» (lo vio el owner).
    expect(find.text("We're not sure about this one"), findsOneWidget);
    // Y el porqué, en inglés: el servidor manda códigos, no frases.
    expect(
      find.textContaining("it's a video, not the official audio"),
      findsOneWidget,
    );

    // Cerrado al abrir: la descartada no se ve.
    expect(find.text('Clandestino en directo'), findsNothing);

    await tester.tap(find.textContaining('rejected version'));
    await tester.pumpAndSettle();

    // Esto es lo que no pasaba.
    expect(find.text('Clandestino en directo'), findsOneWidget);
    expect(
      find.textContaining('the title is different'),
      findsOneWidget,
      reason: 'una descartada tiene que decir por qué se descartó',
    );

    // Y se cierra otra vez: el desplegable es un interruptor, no un billete de
    // ida.
    await tester.tap(find.textContaining('rejected version'));
    await tester.pumpAndSettle();
    expect(find.text('Clandestino en directo'), findsNothing);
  });
}
