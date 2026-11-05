// M23b C7 (`m23b-generation.md` §9, DM-23 y DM-24): `personalization.invalidated`
// y la reapertura del stream releen mixes y recomendaciones; un mix abierto se
// relee sin tocar lo que suena.

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/personalization_sync.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_real_audio_playback.dart';
import '../support/fake_signed_in_session.dart';

class _FakeChannelController extends RealtimeChannelController {
  static final StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

class _CountingMixesRepository implements MixesRepository {
  int listCalls = 0;
  int homeCalls = 0;
  final List<String> detailCalls = <String>[];

  @override
  Future<MixesResult<List<MixSummary>>> listMixes({
    required String baseUrl,
  }) async {
    listCalls++;
    return const MixesSuccess<List<MixSummary>>(<MixSummary>[]);
  }

  @override
  Future<MixesResult<MixDetail>> getMix({
    required String baseUrl,
    required String mixId,
  }) async {
    detailCalls.add(mixId);
    return MixesSuccess<MixDetail>(
      MixDetail(
        summary: MixSummary(
          id: mixId,
          kind: MixKind.daily,
          slot: 1,
          generatedAt: DateTime.utc(2026, 11, 3),
          itemCount: 0,
          artistNames: const <String>[],
        ),
        version: 1,
        items: const [],
      ),
    );
  }

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) => throw UnimplementedError('startRadio');

  @override
  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  }) async {
    homeCalls++;
    return const MixesSuccess<HomeRecommendations>(HomeRecommendations.empty);
  }
}

String _envelope(Map<String, Object?> data) =>
    jsonEncode(<String, Object?>{'data': data});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;
  late _CountingMixesRepository repository;
  late FakeRealAudioPlayback fakeAudio;
  late List<({Duration delay, void Function() run})> scheduled;
  Duration jitter = Duration.zero;

  Future<void> emit(RealtimeEvent event) async {
    _FakeChannelController.controller.add(event);
    await pumpEventQueue();
  }

  /// Carga la lista, las recomendaciones y los detalles `a` y `b`.
  Future<void> loadEverything() async {
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);
    // Los detalles son `autoDispose`: la pantalla de un mix abierto los
    // mantiene vivos, y aquí lo hacen estas suscripciones.
    container.listen(mixDetailProvider('a'), (_, _) {});
    container.listen(mixDetailProvider('b'), (_, _) {});
    await container.read(mixDetailProvider('a').future);
    await container.read(mixDetailProvider('b').future);
    repository.listCalls = 0;
    repository.homeCalls = 0;
    repository.detailCalls.clear();
  }

  /// Los proveedores invalidados sólo vuelven a pedir si alguien los mira.
  Future<void> settle() async {
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);
    await container.read(mixDetailProvider('a').future);
    await container.read(mixDetailProvider('b').future);
  }

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = _CountingMixesRepository();
    fakeAudio = FakeRealAudioPlayback();
    scheduled = <({Duration delay, void Function() run})>[];
    jitter = Duration.zero;
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        realtimeChannelControllerProvider.overrideWith(
          _FakeChannelController.new,
        ),
        mixesRepositoryProvider.overrideWithValue(repository),
        realAudioPlaybackProvider.overrideWithValue(fakeAudio),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        personalizationJitterProvider.overrideWithValue(() => jitter),
        personalizationSchedulerProvider.overrideWithValue(
          (Duration delay, void Function() run) =>
              scheduled.add((delay: delay, run: run)),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(personalizationSyncProvider, (_, _) {});
  });

  group('parser', () {
    test('mixes con ids, tal como lo emite el servidor', () {
      final RealtimeEvent? event = parseRealtimeEvent(
        'personalization.invalidated',
        _envelope(<String, Object?>{
          'scope': 'mixes',
          'mix_ids': <String>['a', 'b'],
        }),
      );
      expect(event, isA<PersonalizationInvalidatedEvent>());
      final PersonalizationInvalidatedEvent parsed =
          event! as PersonalizationInvalidatedEvent;
      expect(parsed.scope, PersonalizationScope.mixes);
      expect(parsed.mixIds, <String>['a', 'b']);
    });

    test('all con mix_ids vacío', () {
      final PersonalizationInvalidatedEvent parsed =
          parseRealtimeEvent(
                'personalization.invalidated',
                _envelope(<String, Object?>{
                  'scope': 'all',
                  'mix_ids': <String>[],
                }),
              )!
              as PersonalizationInvalidatedEvent;
      expect(parsed.scope, PersonalizationScope.all);
      expect(parsed.mixIds, isEmpty);
    });

    test('un scope desconocido se trata como all', () {
      final PersonalizationInvalidatedEvent parsed =
          parseRealtimeEvent(
                'personalization.invalidated',
                _envelope(<String, Object?>{
                  'scope': 'galaxy',
                  'mix_ids': <String>[],
                }),
              )!
              as PersonalizationInvalidatedEvent;
      expect(parsed.scope, PersonalizationScope.all);
    });

    test('sin scope se trata como all y no pierde el aviso', () {
      final PersonalizationInvalidatedEvent parsed =
          parseRealtimeEvent(
                'personalization.invalidated',
                _envelope(<String, Object?>{'mix_ids': <String>[]}),
              )!
              as PersonalizationInvalidatedEvent;
      expect(parsed.scope, PersonalizationScope.all);
    });

    test('una carga rota se descarta sin lanzar', () {
      expect(
        parseRealtimeEvent(
          'personalization.invalidated',
          _envelope(<String, Object?>{'scope': 7}),
        ),
        isNull,
      );
      expect(
        parseRealtimeEvent('personalization.invalidated', 'no es json'),
        isNull,
      );
    });
  });

  test('mixes invalida al momento sólo esos detalles', () async {
    await loadEverything();

    await emit(
      const PersonalizationInvalidatedEvent(
        scope: PersonalizationScope.mixes,
        mixIds: <String>['a'],
      ),
    );
    await settle();

    expect(scheduled, isEmpty);
    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);
    expect(repository.detailCalls, <String>['a']);
  });

  test('all espera como mucho 2 s y lo invalida todo', () async {
    await loadEverything();
    jitter = const Duration(milliseconds: 1500);

    await emit(
      const PersonalizationInvalidatedEvent(
        scope: PersonalizationScope.all,
        mixIds: <String>[],
      ),
    );

    expect(scheduled, hasLength(1));
    expect(scheduled.single.delay, lessThanOrEqualTo(personalizationMaxJitter));
    expect(scheduled.single.delay, jitter);
    // Antes del retardo no se ha tocado nada.
    expect(repository.listCalls, 0);

    scheduled.single.run();
    await settle();

    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);
    expect(repository.detailCalls, unorderedEquals(<String>['a', 'b']));
  });

  test('status_changed invalida mixes y recomendaciones al momento', () async {
    await loadEverything();

    await emit(const PersonalizationStatusChangedEvent());
    await settle();

    expect(scheduled, isEmpty);
    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);
    expect(repository.detailCalls, isEmpty);
  });

  test('reabrir el stream (hello) relee todo', () async {
    await loadEverything();

    await emit(
      const RealtimeHello(
        sessionId: 's1',
        heartbeatSeconds: 15,
        streamTtlSeconds: 840,
      ),
    );
    expect(scheduled, hasLength(1));
    scheduled.single.run();
    await settle();

    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);
    expect(repository.detailCalls, unorderedEquals(<String>['a', 'b']));
  });

  test(
    'un retardo de una sesión anterior no relee tras cambiar de usuario',
    () async {
      await loadEverything();
      await emit(
        const PersonalizationInvalidatedEvent(
          scope: PersonalizationScope.all,
          mixIds: <String>[],
        ),
      );
      final void Function() stale = scheduled.single.run;

      FakeSignedInSession.userId = 'user-b';
      container.invalidate(sessionControllerProvider);
      await pumpEventQueue();
      repository.listCalls = 0;
      stale();
      await pumpEventQueue();

      expect(repository.listCalls, 0);
    },
  );

  test('un mix abierto se relee y la reproducción sigue', () async {
    container.read(queueControllerProvider.notifier).setQueue(<String>[
      'track-thunder',
      'track-back-in-black',
    ]);
    container
        .read(playbackControllerProvider.notifier)
        .playTrack('track-thunder');
    final PlaybackSessionState before = container.read(
      playbackControllerProvider,
    );
    expect(before.playbackState, PlaybackState.playing);
    await loadEverything();

    await emit(
      const PersonalizationInvalidatedEvent(
        scope: PersonalizationScope.mixes,
        mixIds: <String>['a'],
      ),
    );
    await settle();

    expect(repository.detailCalls, <String>['a']);
    final PlaybackSessionState after = container.read(
      playbackControllerProvider,
    );
    expect(after.currentTrackId, 'track-thunder');
    expect(after.playbackState, PlaybackState.playing);
    expect(fakeAudio.calls, isNot(contains('pause')));
    expect(fakeAudio.calls, isNot(contains('stop')));
  });
}
