/// El controlador de "Needs your pick" (M12) contra un repositorio falso.
///
/// Lo que se fija aquí son las cuatro decisiones que no se ven leyendo la
/// pantalla: que una pista que se identifica sola **no** abre una segunda
/// petición, que "ninguna de éstas" manda `null` y no un candidato, que un
/// `409` no es un fallo que haya que reintentar, y que el desplegable de
/// descartadas nace cerrado.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/features/downloads/needs_pick_screen.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/needs_pick_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/quiet_downloads_sync.dart';

class _FakeMatchingRepository implements MatchingRepository {
  _FakeMatchingRepository({
    required this.requestResult,
    this.readResult,
    this.readSequence = const <ResolutionReadResult>[],
    this.chooseGate,
    this.requestResults = const <ResolutionRequestResult>[],
    this.firstRequestGate,
    this.chooseResult = const ChoiceSuccess(
      ChoiceResponse(state: 'resolved_manual', identityConfirmed: true),
    ),
  });

  final ResolutionRequestResult requestResult;
  final ResolutionReadResult? readResult;

  /// Si no está vacía, cada lectura devuelve la siguiente (la última se
  /// repite); permite que la recarga tras un 409 falle.
  final List<ResolutionReadResult> readSequence;

  /// Si existe, `choose` espera a que la prueba lo suelte: una elección en vuelo.
  final Completer<void>? chooseGate;

  /// Si no está vacía, la petición n-ésima devuelve el elemento n-ésimo (la
  /// última se repite).
  final List<ResolutionRequestResult> requestResults;

  /// Retiene solo la primera petición: la de la sesión que se va.
  final Completer<void>? firstRequestGate;
  final ChoiceResult chooseResult;

  int requests = 0;
  int reads = 0;
  final List<String?> chosen = <String?>[];

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async {
    requests++;
    final int call = requests;
    if (call == 1) {
      await firstRequestGate?.future;
    }
    if (requestResults.isNotEmpty) {
      return requestResults[(call - 1).clamp(0, requestResults.length - 1)];
    }
    return requestResult;
  }

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    reads++;
    if (readSequence.isNotEmpty) {
      return readSequence[(reads - 1).clamp(0, readSequence.length - 1)];
    }
    return readResult ??
        const ResolutionReadFailure(MatchingErrorCode.invalidResponse);
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    chosen.add(videoId);
    await chooseGate?.future;
    return chooseResult;
  }
}

MatchCandidateResponse _candidate({
  String videoId = 'aaaaaaaaaaa',
  MatchBand band = MatchBand.medium,
  List<String> degradations = const <String>['no es el audio oficial'],
  String? discardReason,
}) {
  return MatchCandidateResponse(
    videoId: videoId,
    title: 'Halcyon Drift',
    artists: const <String>['Nebula Choir'],
    albumTitle: 'Glass Orbit',
    durationSeconds: 150,
    isOfficialAudio: false,
    band: band,
    degradations: degradations,
    discardReason: discardReason,
  );
}

ProviderContainer _container(_FakeMatchingRepository repo) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      matchingRepositoryProvider.overrideWithValue(repo),
      sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ...quietDownloadsSync,
    ],
  );
  addTearDown(container.dispose);
  return container;
}

/// Una sesión con servidor, que es lo único que el controlador le pide.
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

void main() {
  test('una pista que se identifica sola no pide el expediente', () async {
    // 28 de 30 canciones reales acaban así (`m11-matching.md` §14), que es el
    // caso normal. Pedir el expediente sería una petición para no enseñar nada.
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'resolved_auto',
          needsYourPick: false,
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');

    expect(
      container.read(needsPickControllerProvider).status,
      NeedsPickStatus.settled,
    );
    expect(repo.reads, 0, reason: 'pidió el expediente sin tener qué enseñar');
  });

  test('cuando hay que preguntar, carga el expediente', () async {
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: <MatchCandidateResponse>[
            _candidate(videoId: 'ddddddddddd', discardReason: 'title_mismatch'),
          ],
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final NeedsPickState estado = container.read(needsPickControllerProvider);

    expect(estado.status, NeedsPickStatus.needsChoice);
    expect(estado.candidates, hasLength(1));
    expect(estado.discarded, hasLength(1));
    expect(
      estado.discardedExpanded,
      isFalse,
      reason: 'el desplegable de descartadas tiene que nacer cerrado (D-110)',
    );
  });

  test('«ninguna de éstas» manda null, no un candidato', () async {
    // §13.3 punto 4. Si mandara el primer candidato "por defecto", afirmaría
    // una identidad en la pool compartida que el usuario acaba de negar.
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
      chooseResult: const ChoiceSuccess(
        ChoiceResponse(state: 'dismissed', identityConfirmed: false),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final bool? aceptado = await container
        .read(needsPickControllerProvider.notifier)
        .choose(null);

    expect(aceptado, isTrue);
    expect(repo.chosen, <String?>[null]);
  });

  test('elegir un candidato manda su identificador', () async {
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate(videoId: 'bbbbbbbbbbb')],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    await container.read(needsPickControllerProvider.notifier).choose(
      'bbbbbbbbbbb',
    );

    expect(repo.chosen, <String?>['bbbbbbbbbbb']);
    expect(
      container.read(needsPickControllerProvider).status,
      NeedsPickStatus.settled,
    );
  });

  test('un 409 no es un fallo que haya que reintentar', () async {
    // Alguien eligió desde otro dispositivo. La decisión está tomada, así que
    // la hoja se cierra en vez de ofrecer reintentar algo que ya pasó. Es lo
    // único que se lo cuenta mientras no exista el canal de eventos (D-107).
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
      chooseResult: const ChoiceFailure(MatchingErrorCode.notPending),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final bool? aceptado = await container
        .read(needsPickControllerProvider.notifier)
        .choose('aaaaaaaaaaa');

    expect(aceptado, isTrue, reason: 'un 409 cierra la hoja, no la deja abierta');
    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.settled);
    expect(estado.error, MatchingErrorCode.notPending);
  });

  test('409 version_taken con expired pasa a settled con ese estado', () async {
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'expired',
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final bool? aceptado = await container
        .read(needsPickControllerProvider.notifier)
        .choose('aaaaaaaaaaa');

    expect(aceptado, isFalse);
    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.settled);
    expect(estado.serverState, 'expired');
    expect(needsPickMessageFor(estado), AppStrings.needsPickExpired);
  });

  test('un expediente needs_choice sin elegibles al leerse es expired', () async {
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: const ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[],
          discarded: <MatchCandidateResponse>[],
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');

    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.settled);
    expect(estado.serverState, 'expired');
  });

  test('un fallo de red sí deja la hoja para reintentar', () async {
    // El control negativo del caso anterior: sin él, un `choose` que devolviera
    // siempre `true` pasaría aquella prueba sin distinguir nada.
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
      chooseResult: const ChoiceFailure(MatchingErrorCode.network),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final bool? aceptado = await container
        .read(needsPickControllerProvider.notifier)
        .choose('aaaaaaaaaaa');

    expect(aceptado, isFalse);
    expect(
      container.read(needsPickControllerProvider).status,
      NeedsPickStatus.failed,
    );
  });

  test('sin permiso de descarga el fallo se distingue del de red', () async {
    // `downloads.request` es retirable por usuario (ADR-0006 §1). Meterlo en el
    // cubo de red haría que la pantalla ofreciera reintentar algo que nunca va
    // a funcionar.
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestFailure(
        MatchingErrorCode.forbidden,
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final NeedsPickState estado = container.read(needsPickControllerProvider);

    expect(estado.status, NeedsPickStatus.failed);
    expect(estado.error, MatchingErrorCode.forbidden);
  });

  test('la banda llega del servidor y no se calcula aquí (D-33)', () {
    // Una banda desconocida cae a `low`, que es el lado seguro: se pregunta.
    // Nunca a `high`, que asociaría sola.
    expect(MatchBand.fromWire('high'), MatchBand.high);
    expect(MatchBand.fromWire('medium'), MatchBand.medium);
    expect(MatchBand.fromWire('low'), MatchBand.low);
    expect(MatchBand.fromWire('excelentisima'), MatchBand.low);
    expect(MatchBand.fromWire(null), MatchBand.low);
  });

  test('el mensaje depende del estado real, no de «no hay que preguntar»', () async {
    // `CR-4`: `no_candidates`, `transient_failure` e `insufficient_metadata`
    // tambien llegan con `needs_your_pick == false`. Tratarlos como
    // «identificada» hacia que la app dijera que habia identificado una cancion
    // que no encontro, y para el transitorio escondia que reintentar si sirve.
    for (final String estadoServidor in <String>[
      'resolved_auto',
      'no_candidates',
      'transient_failure',
      'insufficient_metadata',
    ]) {
      final _FakeMatchingRepository repo = _FakeMatchingRepository(
        requestResult: ResolutionRequestSuccess(
          ResolutionRequestResponse(
            id: 'r1',
            state: estadoServidor,
            needsYourPick: false,
          ),
        ),
      );
      final ProviderContainer container = _container(repo);

      await container.read(needsPickControllerProvider.notifier).start('t1');
      final NeedsPickState estado = container.read(needsPickControllerProvider);

      expect(estado.status, NeedsPickStatus.settled);
      expect(
        estado.serverState,
        estadoServidor,
        reason: 'el estado del servidor se perdio: sin el no se puede decir la verdad',
      );
    }
  });

  test('abrir para otra pista no deja el estado de la anterior', () async {
    // `CR-5`: el provider es global y no guardaba a que pista pertenecia lo que
    // tenia dentro. Abrir la hoja para B mientras A resolvia enseñaba los
    // candidatos de **A**, y un toque en «None of these» alli descartaba la
    // resolucion de la otra cancion.
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'rA',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'rA',
          trackId: 'tA',
          state: 'needs_choice',
          targetTitle: 'La de A',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('tA');
    expect(container.read(needsPickControllerProvider).trackId, 'tA');

    // Y ahora B, con un repositorio que falla: lo que no puede quedar es el
    // expediente de A en pantalla mientras se mira B.
    final ProviderContainer container2 = _container(
      _FakeMatchingRepository(
        requestResult: const ResolutionRequestFailure(MatchingErrorCode.network),
      ),
    );
    await container2.read(needsPickControllerProvider.notifier).start('tB');
    final NeedsPickState estadoB = container2.read(needsPickControllerProvider);

    expect(estadoB.trackId, 'tB');
    expect(estadoB.candidates, isEmpty, reason: 'quedaron candidatos de otra pista');
    expect(estadoB.status, NeedsPickStatus.failed);
  });

  test('«no se sabe» no es «no es audio oficial»', () {
    // `CR-3`: el servidor mandaba un booleano que colapsaba los dos casos, asi
    // que la pantalla pintaba «Video» para una grabacion de tipo desconocido.
    expect(
      MatchCandidateResponse.fromJson(<String, dynamic>{
        'video_id': 'aaaaaaaaaaa',
        'title': 'T',
        'artists': <String>[],
        'album_title': null,
        'duration_s': 100,
        'is_official_audio': null,
        'band': 'medium',
        'degradations': <String>[],
        'discard_reason': null,
      }).isOfficialAudio,
      isNull,
    );
    expect(
      MatchCandidateResponse.fromJson(<String, dynamic>{
        'video_id': 'aaaaaaaaaaa',
        'title': 'T',
        'artists': <String>[],
        'album_title': null,
        'duration_s': 100,
        'is_official_audio': false,
        'band': 'medium',
        'degradations': <String>[],
        'discard_reason': null,
      }).isOfficialAudio,
      isFalse,
    );
  });

  test('una pista ya identificada llega sin identificador y no revienta', () async {
    // Lo encontro el owner probando la app: "Melora couldn't identify this
    // track right now" para una cancion perfectamente identificada. El arreglo
    // del hallazgo F1 hizo que el servidor devolviera `id: null` cuando la
    // pista ya tenia identidad -- no se vuelve a resolver -- y el cliente lo
    // casteaba con `as String`, asi que reventaba al parsear y caia en el cubo
    // de respuesta invalida.
    //
    // Cuarta vez en la misma junta entre capas: cambie el contrato del servidor
    // y no mire quien lo consumia.
    final ResolutionRequestResponse respuesta =
        ResolutionRequestResponse.fromJson(<String, dynamic>{
          'id': null,
          'state': 'resolved_auto',
          'needs_your_pick': false,
        });

    expect(respuesta.id, isNull);
    expect(respuesta.state, 'resolved_auto');

    final ProviderContainer container = _container(
      _FakeMatchingRepository(
        requestResult: ResolutionRequestSuccess(respuesta),
      ),
    );
    await container.read(needsPickControllerProvider.notifier).start('t1');
    final NeedsPickState estado = container.read(needsPickControllerProvider);

    expect(estado.status, NeedsPickStatus.settled);
    expect(estado.serverState, 'resolved_auto');
  });

  test('M19 C4i2: elegir con version sube el suelo de filas; sin version no '
      'lo mueve', () async {
    ResolutionReadResult dossier() => ResolutionReadSuccess(
      ResolutionResponse(
        id: 'r1',
        trackId: 't1',
        state: 'needs_choice',
        targetTitle: 'Halcyon Drift',
        candidates: <MatchCandidateResponse>[_candidate(videoId: 'bbbbbbbbbbb')],
        discarded: const <MatchCandidateResponse>[],
      ),
    );
    const ResolutionRequestResult needsPick = ResolutionRequestSuccess(
      ResolutionRequestResponse(
        id: 'r1',
        state: 'needs_choice',
        needsYourPick: true,
      ),
    );

    final ProviderContainer withVersion = _container(
      _FakeMatchingRepository(
        requestResult: needsPick,
        readResult: dossier(),
        chooseResult: const ChoiceSuccess(
          ChoiceResponse(
            state: 'resolved_manual',
            identityConfirmed: true,
            version: 9,
          ),
        ),
      ),
    );
    await withVersion.read(needsPickControllerProvider.notifier).start('t1');
    await withVersion
        .read(needsPickControllerProvider.notifier)
        .choose('bbbbbbbbbbb');
    expect(withVersion.read(downloadSyncStoreProvider).rowsFloor, 9);

    final ProviderContainer withoutVersion = _container(
      _FakeMatchingRepository(requestResult: needsPick, readResult: dossier()),
    );
    await withoutVersion.read(needsPickControllerProvider.notifier).start('t1');
    await withoutVersion
        .read(needsPickControllerProvider.notifier)
        .choose('bbbbbbbbbbb');
    expect(withoutVersion.read(downloadSyncStoreProvider).rowsFloor, isNull);
  });

  test('M19 C4i2: pedir la identificacion con version sube el suelo de filas',
      () async {
    final ProviderContainer container = _container(
      _FakeMatchingRepository(
        requestResult: const ResolutionRequestSuccess(
          ResolutionRequestResponse(
            id: null,
            state: 'resolved_auto',
            needsYourPick: false,
            version: 7,
          ),
        ),
      ),
    );

    await container.read(needsPickControllerProvider.notifier).start('t1');

    expect(container.read(downloadSyncStoreProvider).rowsFloor, 7);
  });

  test('M19 C4j: la respuesta de identificar sube el suelo aunque se haya '
      'abierto otra pista', () async {
    final Completer<void> gate = Completer<void>();
    final ProviderContainer container = _container(
      _FakeMatchingRepository(
        requestResult: const ResolutionRequestFailure(MatchingErrorCode.network),
        requestResults: const <ResolutionRequestResult>[
          ResolutionRequestSuccess(
            ResolutionRequestResponse(
              id: null,
              state: 'resolved_auto',
              needsYourPick: false,
              version: 7,
            ),
          ),
          ResolutionRequestFailure(MatchingErrorCode.network),
        ],
        firstRequestGate: gate,
      ),
    );
    final NeedsPickController controller = container.read(
      needsPickControllerProvider.notifier,
    );

    final Future<void> first = controller.start('tA');
    await controller.start('tB');
    gate.complete();
    await first;

    expect(container.read(downloadSyncStoreProvider).rowsFloor, 7);
    expect(container.read(needsPickControllerProvider).trackId, 'tB');
    expect(
      container.read(needsPickControllerProvider).status,
      NeedsPickStatus.failed,
      reason: 'la respuesta de A no debe tocar el estado de B',
    );
  });

  test('M19 C4j: la respuesta de elegir sube el suelo aunque se haya abierto '
      'otra pista', () async {
    final Completer<void> gate = Completer<void>();
    final ProviderContainer container = _container(
      _FakeMatchingRepository(
        requestResult: const ResolutionRequestSuccess(
          ResolutionRequestResponse(
            id: 'r1',
            state: 'needs_choice',
            needsYourPick: true,
          ),
        ),
        requestResults: const <ResolutionRequestResult>[
          ResolutionRequestSuccess(
            ResolutionRequestResponse(
              id: 'r1',
              state: 'needs_choice',
              needsYourPick: true,
            ),
          ),
          ResolutionRequestFailure(MatchingErrorCode.network),
        ],
        readResult: ResolutionReadSuccess(
          ResolutionResponse(
            id: 'r1',
            trackId: 'tA',
            state: 'needs_choice',
            targetTitle: 'La de A',
            candidates: <MatchCandidateResponse>[_candidate()],
            discarded: const <MatchCandidateResponse>[],
          ),
        ),
        chooseGate: gate,
        chooseResult: const ChoiceSuccess(
          ChoiceResponse(
            state: 'resolved_manual',
            identityConfirmed: true,
            version: 9,
          ),
        ),
      ),
    );
    final NeedsPickController controller = container.read(
      needsPickControllerProvider.notifier,
    );
    await controller.start('tA');

    final Future<bool?> choice = controller.choose('aaaaaaaaaaa');
    await controller.start('tB');
    gate.complete();

    expect(await choice, isNull);
    expect(container.read(downloadSyncStoreProvider).rowsFloor, 9);
    expect(container.read(needsPickControllerProvider).trackId, 'tB');
  });

  test('las degradaciones viajan como codigo, no como frase', () {
    // El owner vio la ventana en ingles con el texto en español. El servidor no
    // decide el idioma de la interfaz, y ademas un codigo es mejor evidencia
    // que una frase que alguien reescribira.
    expect(
      AppStrings.needsPickDegradation('not_official_audio'),
      "it's a video, not the official audio",
    );
    expect(
      AppStrings.needsPickDegradations(<String>[
        'duration_unknown',
        'not_official_audio',
      ]),
      "its length isn't known · it's a video, not the official audio",
    );
    // Un codigo que este cliente no conozca sale como texto generico, no como
    // jerga: ADR-0011 §5, evolucion aditiva.
    expect(
      AppStrings.needsPickDegradation('algo_que_no_existe'),
      'Melora is not fully sure about this one',
    );
  });

  test('B3: dismissed y resolved_manual tienen su propio mensaje', () {
    String messageFor(String serverState) => needsPickMessageFor(
      const NeedsPickState.initial().copyWith(
        status: NeedsPickStatus.settled,
        serverState: serverState,
      ),
    );

    expect(messageFor('dismissed'), AppStrings.needsPickAlreadyDismissed);
    expect(messageFor('resolved_manual'), AppStrings.needsPickAlreadyChosen);
    expect(messageFor('resolved_auto'), AppStrings.needsPickResolvedOnItsOwn);
    expect(<String>{
      AppStrings.needsPickAlreadyDismissed,
      AppStrings.needsPickAlreadyChosen,
      AppStrings.needsPickResolvedOnItsOwn,
    }, hasLength(3));
  });

  test('B4: si la recarga tras el 409 falla se conserva el error del 409 y la '
      'versión ocupada sale de la lista', () async {
    final ResolutionReadSuccess dossier = ResolutionReadSuccess(
      ResolutionResponse(
        id: 'r1',
        trackId: 't1',
        state: 'needs_choice',
        targetTitle: 'Halcyon Drift',
        candidates: <MatchCandidateResponse>[
          _candidate(),
          _candidate(videoId: 'bbbbbbbbbbb'),
        ],
        discarded: const <MatchCandidateResponse>[],
      ),
    );
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readSequence: <ResolutionReadResult>[
        dossier,
        const ResolutionReadFailure(MatchingErrorCode.network),
      ],
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'needs_choice',
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    final bool? aceptado = await container
        .read(needsPickControllerProvider.notifier)
        .choose('aaaaaaaaaaa');

    expect(aceptado, isFalse);
    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.needsChoice);
    expect(estado.error, MatchingErrorCode.versionTakenByOtherTrack);
    expect(estado.candidates.map((c) => c.videoId), <String>['bbbbbbbbbbb']);
  });

  test('B-1: con una sola candidata, el 409 y una recarga fallida cierran la '
      'hoja como expired y conservan el 409', () async {
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readSequence: <ResolutionReadResult>[
        ResolutionReadSuccess(
          ResolutionResponse(
            id: 'r1',
            trackId: 't1',
            state: 'needs_choice',
            targetTitle: 'Halcyon Drift',
            candidates: <MatchCandidateResponse>[_candidate()],
            discarded: const <MatchCandidateResponse>[],
          ),
        ),
        const ResolutionReadFailure(MatchingErrorCode.network),
      ],
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'needs_choice',
      ),
    );
    final ProviderContainer container = _container(repo);

    await container.read(needsPickControllerProvider.notifier).start('t1');
    await container
        .read(needsPickControllerProvider.notifier)
        .choose('aaaaaaaaaaa');

    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.settled);
    expect(estado.serverState, 'expired');
    expect(estado.error, MatchingErrorCode.versionTakenByOtherTrack);
    expect(needsPickMessageFor(estado), AppStrings.needsPickExpired);
  });

  test('B-2: el resultado de una elección de la pista anterior no toca la '
      'lista de la nueva', () async {
    final Completer<void> gate = Completer<void>();
    final ResolutionReadSuccess dossier = ResolutionReadSuccess(
      ResolutionResponse(
        id: 'r1',
        trackId: 't1',
        state: 'needs_choice',
        targetTitle: 'Halcyon Drift',
        candidates: <MatchCandidateResponse>[
          _candidate(),
          _candidate(videoId: 'bbbbbbbbbbb'),
        ],
        discarded: const <MatchCandidateResponse>[],
      ),
    );
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestSuccess(
        ResolutionRequestResponse(
          id: 'r1',
          state: 'needs_choice',
          needsYourPick: true,
        ),
      ),
      readSequence: <ResolutionReadResult>[
        dossier,
        dossier,
        const ResolutionReadFailure(MatchingErrorCode.network),
      ],
      chooseGate: gate,
      chooseResult: const ChoiceFailure(
        MatchingErrorCode.versionTakenByOtherTrack,
        state: 'needs_choice',
      ),
    );
    final ProviderContainer container = _container(repo);
    final NeedsPickController controller = container.read(
      needsPickControllerProvider.notifier,
    );

    await controller.start('t1');
    final Future<bool?> pending = controller.choose('aaaaaaaaaaa');
    await Future<void>.delayed(Duration.zero);
    await controller.start('t2');
    gate.complete();
    await pending;

    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.trackId, 't2');
    expect(estado.status, NeedsPickStatus.needsChoice);
    expect(estado.error, isNull);
    expect(estado.candidates, hasLength(2));
  });
  test('start: la respuesta en vuelo de A no se escribe aunque B abra la misma '
      'pista (sin nadie escuchando)', () async {
    final Completer<void> gate = Completer<void>();
    final _FakeMatchingRepository repo = _FakeMatchingRepository(
      requestResult: const ResolutionRequestFailure(MatchingErrorCode.network),
      requestResults: const <ResolutionRequestResult>[
        // La de A: se identificó sola.
        ResolutionRequestSuccess(
          ResolutionRequestResponse(
            id: 'rA',
            state: 'resolved_auto',
            needsYourPick: false,
          ),
        ),
        // La de B: hay que elegir.
        ResolutionRequestSuccess(
          ResolutionRequestResponse(
            id: 'r1',
            state: 'needs_choice',
            needsYourPick: true,
          ),
        ),
      ],
      firstRequestGate: gate,
      readResult: ResolutionReadSuccess(
        ResolutionResponse(
          id: 'r1',
          trackId: 't1',
          state: 'needs_choice',
          targetTitle: 'Halcyon Drift',
          candidates: <MatchCandidateResponse>[_candidate()],
          discarded: const <MatchCandidateResponse>[],
        ),
      ),
    );
    final ProviderContainer container = _container(repo);

    final Future<void> startA = container
        .read(needsPickControllerProvider.notifier)
        .start('t1');
    await Future<void>.delayed(Duration.zero);
    container.invalidate(needsPickControllerProvider);
    await container.read(needsPickControllerProvider.notifier).start('t1');
    gate.complete();
    await startA;

    final NeedsPickState estado = container.read(needsPickControllerProvider);
    expect(estado.status, NeedsPickStatus.needsChoice);
    expect(estado.resolutionId, 'r1');
  });
}
