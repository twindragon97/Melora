// U-C4 (m20-spotify-import.md §1.9, §4.2, §5): `playlist_import.changed`,
// relecturas agrupadas, recuperación con `?active=true` y un único aviso al
// terminar.

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart' as api;
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/fake_spotify_imports_repository.dart';

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

PlaylistImportChangedEvent changed(String importId) =>
    PlaylistImportChangedEvent(
      importId: importId,
      playlistId: 'pl-1',
      state: 'resolving',
    );

api.SpotifyImport job(
  String id, {
  api.SpotifyImportState state = api.SpotifyImportState.resolving,
  int needsPick = 0,
  String? playlistId = 'pl-1',
}) => api.SpotifyImport(
  id: id,
  state: state,
  spotifyId: 'sp',
  spotifyUrl: 'https://open.spotify.com/playlist/sp',
  playlistId: playlistId,
  name: 'All Out 80s',
  downloadRequested: true,
  isPersonalizedMix: false,
  counts: api.SpotifyImportCounts(total: 10, needsPick: needsPick),
  createdAt: DateTime.utc(2026, 10, 29),
);

void main() {
  late ProviderContainer container;
  late FakeSpotifyImportsRepository repository;

  Future<void> emit(RealtimeEvent event) async {
    _FakeChannelController.controller.add(event);
    await pumpEventQueue();
  }

  int getCalls() => repository.calls.where((String c) => c == 'get').length;
  int listCalls() =>
      repository.calls.where((String c) => c == 'listActive').length;
  List<String> toastLabels() => <String>[
    for (final ToastAction a in container.read(toastControllerProvider).actions)
      a.label,
  ];

  Future<void> start() async {
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        api.spotifyImportsRepositoryProvider.overrideWithValue(repository),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);
    container.listen(importSyncProvider, (_, _) {});
    await pumpEventQueue();
  }

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = FakeSpotifyImportsRepository();
  });

  test('un evento de otra importación no sube el contador de ésta', () async {
    repository.onGet = (_) async => api.SpotifyImportSuccess(job('imp-2'));
    await start();
    await emit(changed('imp-2'));
    expect(container.read(importSyncProvider).changes['imp-1'], isNull);
    expect(container.read(importSyncProvider).changes['imp-2'], 1);
  });

  test('una ráfaga de eventos cuesta como mucho dos lecturas', () async {
    final List<Completer<api.SpotifyImportResult<api.SpotifyImport>>> reads =
        <Completer<api.SpotifyImportResult<api.SpotifyImport>>>[];
    repository.onGet = (_) {
      final Completer<api.SpotifyImportResult<api.SpotifyImport>> reply =
          Completer<api.SpotifyImportResult<api.SpotifyImport>>();
      reads.add(reply);
      return reply.future;
    };
    await start();
    for (int i = 0; i < 5; i++) {
      await emit(changed('imp-1'));
    }
    expect(getCalls(), 1, reason: 'una en vuelo; las demás se agrupan');

    reads.first.complete(api.SpotifyImportSuccess(job('imp-1')));
    await pumpEventQueue();
    expect(getCalls(), 2, reason: 'una pendiente tras la primera');

    reads.last.complete(api.SpotifyImportSuccess(job('imp-1')));
    await pumpEventQueue();
    expect(getCalls(), 2);
  });

  test(
    'terminar avisa una sola vez, con Open playlist y Needs your pick',
    () async {
      repository.onListActive = () async =>
          api.SpotifyImportSuccess(<api.SpotifyImport>[job('imp-1')]);
      repository.onGet = (_) async => api.SpotifyImportSuccess(
        job('imp-1', state: api.SpotifyImportState.finished, needsPick: 3),
      );
      await start();
      expect(container.read(importSyncProvider).active, contains('imp-1'));

      await emit(changed('imp-1'));
      expect(
        container.read(toastControllerProvider).message,
        contains('All Out 80s'),
      );
      expect(toastLabels(), <String>['Open playlist', 'Needs your pick']);
      expect(container.read(importSyncProvider).active, isEmpty);

      container.read(toastControllerProvider.notifier).dismiss();
      await emit(changed('imp-1'));
      expect(
        container.read(toastControllerProvider).message,
        isNull,
        reason: 'el mismo final no avisa dos veces',
      );
    },
  );

  test('sin elecciones pendientes no hay Needs your pick', () async {
    repository.onListActive = () async =>
        api.SpotifyImportSuccess(<api.SpotifyImport>[job('imp-1')]);
    repository.onGet = (_) async => api.SpotifyImportSuccess(
      job('imp-1', state: api.SpotifyImportState.finished),
    );
    await start();
    await emit(changed('imp-1'));
    expect(toastLabels(), <String>['Open playlist']);
  });

  test('una importación que falla ofrece Try again', () async {
    repository.onListActive = () async =>
        api.SpotifyImportSuccess(<api.SpotifyImport>[job('imp-1')]);
    repository.onGet = (_) async => api.SpotifyImportSuccess(
      job('imp-1', state: api.SpotifyImportState.failed),
    );
    await start();
    await emit(changed('imp-1'));
    expect(toastLabels(), <String>['Try again']);
  });

  test('con la pantalla de progreso abierta no hay aviso', () async {
    repository.onPreview = (_) async =>
        api.SpotifyImportSuccess(samplePreview());
    repository.onCreate =
        ({required url, required download, required allowDuplicate}) async =>
            api.SpotifyImportSuccess(sampleJob());
    repository.onGet = (_) async => api.SpotifyImportSuccess(
      job('imp-1', state: api.SpotifyImportState.finished),
    );
    await start();
    final ImportController controller = container.read(
      importControllerProvider.notifier,
    );
    await controller.start(
      'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe',
    );
    await controller.confirm();
    await emit(changed('imp-1'));
    expect(container.read(toastControllerProvider).message, isNull);
  });

  test(
    'recuperación: al arrancar y en cada hello se pide ?active=true',
    () async {
      repository.onListActive = () async =>
          api.SpotifyImportSuccess(<api.SpotifyImport>[job('imp-9')]);
      await start();
      expect(listCalls(), 1);
      expect(container.read(importSyncProvider).active, contains('imp-9'));

      await emit(
        const RealtimeHello(
          sessionId: 's',
          heartbeatSeconds: 15,
          streamTtlSeconds: 840,
        ),
      );
      expect(listCalls(), 2);
      expect(
        container.read(toastControllerProvider).message,
        isNull,
        reason: 'recuperar no avisa',
      );
    },
  );

  test(
    'hello con una activa que ya terminó: se relee, se quita y avisa una vez',
    () async {
      repository.onListActive = () async =>
          api.SpotifyImportSuccess(<api.SpotifyImport>[job('imp-1')]);
      await start();
      expect(container.read(importSyncProvider).active, contains('imp-1'));

      repository.onListActive = () async =>
          const api.SpotifyImportSuccess<List<api.SpotifyImport>>(
            <api.SpotifyImport>[],
          );
      repository.onGet = (_) async => api.SpotifyImportSuccess(
        job('imp-1', state: api.SpotifyImportState.finished),
      );
      const RealtimeHello hello = RealtimeHello(
        sessionId: 's',
        heartbeatSeconds: 15,
        streamTtlSeconds: 840,
      );
      await emit(hello);
      expect(container.read(importSyncProvider).active, isEmpty);
      expect(getCalls(), 1);
      expect(toastLabels(), <String>['Open playlist']);

      container.read(toastControllerProvider.notifier).dismiss();
      await emit(hello);
      expect(container.read(toastControllerProvider).message, isNull);
      expect(getCalls(), 1, reason: 'ya no está en active: no se relee más');
    },
  );

  test('una respuesta de otra sesión se descarta', () async {
    final Completer<api.SpotifyImportResult<api.SpotifyImport>> reply =
        Completer<api.SpotifyImportResult<api.SpotifyImport>>();
    repository.onGet = (_) => reply.future;
    await start();
    await emit(changed('imp-1'));
    expect(getCalls(), 1);

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    await pumpEventQueue();

    reply.complete(api.SpotifyImportSuccess(job('imp-1')));
    await pumpEventQueue();
    expect(
      container.read(importSyncProvider).active,
      isEmpty,
      reason: 'la importación de user-a no entra en el estado de user-b',
    );
  });

  test(
    'el mismo usuario que sale y vuelve a entrar descarta la respuesta vieja',
    () async {
      final Completer<api.SpotifyImportResult<api.SpotifyImport>> reply =
          Completer<api.SpotifyImportResult<api.SpotifyImport>>();
      repository.onGet = (_) => reply.future;
      await start();
      await emit(changed('imp-1'));
      expect(getCalls(), 1);

      final FakeSignedInSession session =
          container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession;
      session.signInAs(null);
      await pumpEventQueue();
      session.signInAs('user-a');
      await pumpEventQueue();

      reply.complete(api.SpotifyImportSuccess(job('imp-1')));
      await pumpEventQueue();
      expect(
        container.read(importSyncProvider).active,
        isEmpty,
        reason:
            'la respuesta es de la sesión anterior aunque el usuario sea el mismo',
      );
    },
  );

  test('el evento nuevo se interpreta y uno desconocido sigue descartado', () {
    final String envelope = jsonEncode(<String, Object?>{
      'v': 1,
      'data': <String, Object?>{
        'import_id': 'imp-1',
        'playlist_id': null,
        'state': 'resolving',
      },
    });
    final RealtimeEvent? event = parseRealtimeEvent(
      'playlist_import.changed',
      envelope,
    );
    expect(event, isA<PlaylistImportChangedEvent>());
    expect((event! as PlaylistImportChangedEvent).importId, 'imp-1');
    expect((event as PlaylistImportChangedEvent).playlistId, isNull);
    expect(parseRealtimeEvent('playlist_import.future', envelope), isNull);
  });
}
