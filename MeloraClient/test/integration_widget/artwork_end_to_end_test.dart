// M27 C-IT (m27-artwork §5): la escalera de carátulas de punta a punta con los
// proveedores reales: almacén, cargador, caché en disco, decodificador de
// BlurHash, `ArtworkImage.server`, brillo, sincronización por el canal de
// eventos y los proveedores de la raíz (perfiles del handshake, cargador).
//
// Solo se falsean los bordes: el cliente HTTP de bytes, el repositorio de
// renovación y el flujo de eventos del canal.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/data/api/artwork_tickets.dart';
import 'package:melora_client/state/artwork_tickets_provider.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_realtime_sync.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/artwork_ticket_renewer.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/artwork_provider.dart';
import 'package:melora_client/ui/artwork_shimmer.dart';

import '../support/fake_signed_in_session.dart';

const String _idA = '11111111-2222-3333-4444-555555555555';
const String _idB = '66666666-7777-8888-9999-000000000000';
const String _blurhash = 'LEHV6nWB2yk8pyo0adR*.7kCMdnj';

/// PNG de 1 x 1 píxel.
final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
);

const List<ArtworkProfile> _ladder = <ArtworkProfile>[
  ArtworkProfile(name: 'p1', maxPx: 192),
  ArtworkProfile(name: 'p2', maxPx: 320),
];

ServerArtwork _artwork(
  String id,
  ServerArtworkState state, {
  String? blurhash,
  int ticket = 1,
}) => ServerArtwork(
  artworkId: id,
  state: state,
  blurhash: blurhash,
  urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=t$ticket',
  expiresAt: DateTime.utc(2026, 10, 26, 12 + ticket),
);

// -- bordes falsos ------------------------------------------------------------

class _FakeBytesClient implements ArtworkBytesClient {
  final List<String> urls = <String>[];
  FutureOr<ArtworkLoadResult> Function(String url) respond = (_) =>
      ArtworkBytes(_png);

  @override
  Future<ArtworkLoadResult> fetch(String url) async {
    urls.add(url);
    return respond(url);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Renovación: como la real, fusiona en el almacén lo que el servidor devuelve.
class _FakeTickets implements ArtworkTicketsRepository {
  _FakeTickets(this._store);

  final ArtworkStore Function() _store;
  final List<List<String>> calls = <List<String>>[];
  List<ServerArtwork> Function(List<String> ids) reply = (_) =>
      const <ServerArtwork>[];

  /// Lo que tarda el servidor en contestar la renovación (reloj falso).
  Duration latency = Duration.zero;

  @override
  Future<ArtworkRenewalResult> renew({
    required String baseUrl,
    required Iterable<String> artworkIds,
  }) async {
    final List<String> ids = artworkIds.toList();
    calls.add(ids);
    if (latency > Duration.zero) await Future<void>.delayed(latency);
    final List<ServerArtwork> renewed = reply(ids);
    _store().mergeAll(renewed);
    return ArtworkRenewalSuccess(mergedCount: renewed.length);
  }
}

class _FakeChannelController extends RealtimeChannelController {
  static StreamController<RealtimeEvent> controller =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => controller.stream;

  static RealtimeConnectionState initial = const RealtimeStopped();

  @override
  RealtimeConnectionState build() => initial;

  void setConnection(RealtimeConnectionState next) => state = next;
}

/// La sesión de la raíz: servidor con los perfiles que anunció el handshake.
class _SessionWithProfiles extends FakeSignedInSession {
  @override
  SessionState build() {
    final SessionState base = super.build();
    return base.copyWith(
      server: base.server!.copyWith(artworkProfiles: _ladder),
    );
  }
}

const RealtimeHello _hello = RealtimeHello(
  sessionId: 's1',
  heartbeatSeconds: 15,
  streamTtlSeconds: 840,
);

// -- arnés --------------------------------------------------------------------

class _Harness {
  _Harness({
    required this.container,
    required this.client,
    required this.tickets,
    required this.cache,
  });

  final ProviderContainer container;
  final _FakeBytesClient client;
  final _FakeTickets tickets;
  final ArtworkDiskCache cache;

  ArtworkStore get store => container.read(artworkStoreProvider.notifier);

  void emit(RealtimeEvent event) =>
      _FakeChannelController.controller.add(event);

  void setChannel(RealtimeConnectionState next) =>
      (container.read(realtimeChannelControllerProvider.notifier)
              as _FakeChannelController)
          .setConnection(next);
}

/// Cuenta las llamadas al cargador: sin URL el cargador falla sin tocar el
/// cliente de bytes, así que `client.urls` no basta para probar que no se pidió.
class _CountingLoader extends ArtworkLoader {
  _CountingLoader({
    required super.cache,
    required super.client,
    required super.resolveUrl,
    super.now,
  });

  static int loadCalls = 0;

  @override
  Future<ArtworkLoadResult> load(String artworkId, String profile) {
    loadCalls++;
    return super.load(artworkId, profile);
  }
}

/// Observa la sincronización como lo hace `MeloraApp`, dentro de un
/// `ShimmerScope`.
class _Root extends ConsumerWidget {
  const _Root({required this.child, required this.disableAnimations});

  final Widget child;
  final bool disableAnimations;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    ref.watch(artworkRealtimeSyncProvider);
    return MaterialApp(
      theme: MeloraTheme.mobile(),
      builder: (BuildContext context, Widget? app) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(disableAnimations: disableAnimations),
        child: ShimmerScope(child: app!),
      ),
      home: Scaffold(body: Center(child: child)),
    );
  }
}

Widget _cover(String id) =>
    ArtworkImage.server(artworkId: id, fallbackText: 'Guns Roses', size: 96);

late Directory _cacheDirectory;

/// Reloj del renovador de tickets: por defecto, tres horas antes de que
/// caduque el ticket 1 de [_artwork].
DateTime _renewalNow = DateTime.utc(2026, 10, 26, 10);

/// Las E/S de disco y la decodificación son reales y no avanzan con el reloj
/// falso: se les da tiempo real después de avanzar el falso [fake].
Future<void> _tick(WidgetTester tester, [Duration fake = Duration.zero]) async {
  await tester.pump(fake);
  // Varias vueltas: cada eslabón (escritura, lectura, decodificación) sólo
  // avanza cuando la vuelta anterior reconstruyó el árbol.
  for (int round = 0; round < 14; round++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 25)),
    );
    await tester.pump();
  }
}

/// Espera a que la portada esté pintada y lo afirma. La decodificación del
/// códec es trabajo real fuera del reloj falso y, con la máquina cargada,
/// puede tardar más que las vueltas fijas de [_tick]: aquí se sigue dando
/// tiempo real (sin avanzar el reloj falso) hasta que aparece, con tope.
Future<void> _expectPainted(WidgetTester tester, {String? reason}) async {
  for (int attempt = 0;
      attempt < 200 && _paintedCover.evaluate().length != 1;
      attempt++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 25)),
    );
    await tester.pump();
  }
  expect(_paintedCover, findsOneWidget, reason: reason);
}

Future<_Harness> _mount(
  WidgetTester tester, {
  required Widget child,
  bool disableAnimations = false,
  DateTime Function()? now,
  bool channelOpen = false,
}) async {
  _FakeChannelController.initial = channelOpen
      ? const RealtimeOpen()
      : const RealtimeStopped();
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetDevicePixelRatio);
  _FakeChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  addTearDown(() => _FakeChannelController.controller.close());

  final ArtworkDiskCache cache = ArtworkDiskCache(
    directory: _cacheDirectory,
    profiles: <String>{for (final ArtworkProfile p in _ladder) p.name},
  );
  final _FakeBytesClient client = _FakeBytesClient();
  late final _Harness harness;
  late final _FakeTickets tickets;

  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SessionWithProfiles.new),
      realtimeChannelControllerProvider.overrideWith(
        _FakeChannelController.new,
      ),
      artworkRenewalClockProvider.overrideWithValue(() => _renewalNow),
      artworkDiskCacheProvider.overrideWith((Ref ref) => cache),
      artworkBytesClientProvider.overrideWithValue(client),
      artworkTicketsRepositoryProvider.overrideWith(
        (Ref ref) => tickets = _FakeTickets(
          () => ref.read(artworkStoreProvider.notifier),
        ),
      ),
      if (now != null)
        artworkLoaderProvider.overrideWith((Ref ref) {
          final ArtworkStore store = ref.read(artworkStoreProvider.notifier);
          final String baseUrl = ref.watch(
            sessionControllerProvider.select((SessionState s) => s.server!.url),
          );
          return _CountingLoader(
            cache: cache,
            client: client,
            now: now,
            resolveUrl: (String id, String profile) =>
                resolveArtworkUrl(baseUrl, store.lookup(id), profile),
          );
        }),
    ],
  );
  addTearDown(container.dispose);
  // Lectura previa para que el repositorio falso exista antes de usarlo.
  container.read(artworkTicketsRepositoryProvider);
  harness = _Harness(
    container: container,
    client: client,
    tickets: tickets,
    cache: cache,
  );

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: _Root(disableAnimations: disableAnimations, child: child),
    ),
  );
  await _tick(tester);
  return harness;
}

Finder get _blurhashLayer => find.byKey(blurhashLayerKey);
Finder get _shimmer => find.byKey(shimmerBandKey);
Finder get _fade => find.descendant(
  of: find.byType(ArtworkImage),
  matching: find.byType(AnimatedOpacity),
);
Finder get _paintedCover => find.byWidgetPredicate(
  (Widget w) => w is RawImage && w.key != blurhashLayerKey,
);

double _fadeOpacity(WidgetTester tester) =>
    tester.renderObject<RenderAnimatedOpacity>(_fade).opacity.value;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
    FakeSignedInSession.userId = 'user-a';
    _CountingLoader.loadCalls = 0;
    _renewalNow = DateTime.utc(2026, 10, 26, 10);
    _cacheDirectory = Directory.systemTemp.createTempSync('melora_artwork_it_');
  });

  tearDown(() {
    if (_cacheDirectory.existsSync()) {
      try {
        _cacheDirectory.deleteSync(recursive: true);
      } on FileSystemException {
        // Windows aún tiene abierto un fichero de la prueba; es un directorio
        // temporal del sistema y no afecta al resultado.
      }
    }
  });

  testWidgets('1. escalera: iniciales, BlurHash, brillo a 300 ms y portada '
      'con fundido', (WidgetTester tester) async {
    // Con el canal abierto una `pending` espera el evento (§3.6).
    final _Harness h = await _mount(
      tester,
      child: _cover(_idA),
      channelOpen: true,
    );
    h.store.merge(_artwork(_idA, ServerArtworkState.pending));
    await _tick(tester);

    expect(find.text('GR'), findsOneWidget);
    expect(_blurhashLayer, findsNothing);

    h.emit(
      ArtworkChangedEvent(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
      ]),
    );
    await _tick(tester, const Duration(milliseconds: 100));
    expect(_blurhashLayer, findsOneWidget);
    expect(find.text('GR'), findsNothing);
    expect(_shimmer, findsNothing);

    await _tick(tester, const Duration(milliseconds: 150));
    expect(_shimmer, findsNothing, reason: 'a 250 ms aún no');
    await _tick(tester, const Duration(milliseconds: 60));
    expect(_shimmer, findsOneWidget, reason: 'a 310 ms ya brilla');

    // Disponible, pero los bytes no llegan: sigue el brillo sobre el BlurHash.
    final Completer<ArtworkLoadResult> gate = Completer<ArtworkLoadResult>();
    h.client.respond = (_) => gate.future;
    h.emit(
      ArtworkChangedEvent(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      ]),
    );
    await _tick(tester);
    expect(h.client.urls, hasLength(1));
    expect(_shimmer, findsOneWidget);
    expect(_fade, findsNothing);

    gate.complete(ArtworkBytes(_png));
    await _tick(tester);
    await _expectPainted(tester);
    // El fundido arranca en el fotograma siguiente al que pinta la portada;
    // sin este, con la máquina cargada los 100 ms de abajo lo arrancarían.
    await tester.pump();
    expect(_fade, findsOneWidget);
    expect(_fadeOpacity(tester), lessThan(1));
    expect(_shimmer, findsNothing);
    await tester.pump(const Duration(milliseconds: 100));
    expect(_fadeOpacity(tester), inExclusiveRange(0, 1));
    await tester.pump(const Duration(milliseconds: 150));
    expect(_fadeOpacity(tester), 1);
    expect(_shimmer, findsNothing);
  });

  testWidgets('2. sin bytes, el brillo para a los 5 s y el BlurHash se queda', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _mount(tester, child: _cover(_idA));
    h.client.respond = (_) => Completer<ArtworkLoadResult>().future;
    h.store.merge(
      _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
    );
    await _tick(tester);
    await _tick(tester, const Duration(milliseconds: 400));
    expect(_shimmer, findsOneWidget);

    await _tick(tester, const Duration(milliseconds: 4400));
    expect(_shimmer, findsOneWidget, reason: 'a 4,95 s aún brilla');
    await _tick(tester, const Duration(milliseconds: 300));
    expect(_shimmer, findsNothing);
    expect(_blurhashLayer, findsOneWidget);
    expect(find.text('GR'), findsNothing);
    expect(_paintedCover, findsNothing);
  });

  group('3. movimiento reducido', () {
    Future<void> check(WidgetTester tester, {required bool disable}) async {
      final _Harness h = await _mount(
        tester,
        child: _cover(_idA),
        disableAnimations: disable,
        channelOpen: true,
      );
      h.store.merge(
        _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
      );
      await _tick(tester, const Duration(milliseconds: 1000));
      expect(_blurhashLayer, findsOneWidget);
      expect(_shimmer, findsNothing, reason: 'ni a 1 s de espera');

      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      await _expectPainted(tester);
      expect(_fade, findsNothing, reason: 'la portada sale en seco');
      expect(_shimmer, findsNothing);
    }

    testWidgets('disableAnimations', (WidgetTester tester) async {
      await check(tester, disable: true);
    });

    testWidgets('reduceMotion de la plataforma', (WidgetTester tester) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      await check(tester, disable: false);
    });
  });

  testWidgets('4. un ticket nuevo no vuelve a pedir la imagen ni al renovar '
      'ni al reaparecer la portada', (WidgetTester tester) async {
    final _Harness h = await _mount(tester, child: _cover(_idA));
    h.store.merge(
      _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
    );
    await _tick(tester);
    await _tick(tester, const Duration(milliseconds: 400));
    expect(h.client.urls, hasLength(1));
    expect(h.client.urls.single, contains('ticket=t1'));
    await _expectPainted(tester);

    // Mismo artwork_id, URL y caducidad nuevas.
    h.emit(
      ArtworkChangedEvent(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.available, ticket: 2),
      ]),
    );
    await _tick(tester, const Duration(milliseconds: 400));
    expect(
      h.store.lookup(_idA)!.urlTemplate,
      contains('ticket=t2'),
      reason: 'el almacén sí guarda el ticket nuevo',
    );
    expect(h.client.urls, hasLength(1));
    expect(_shimmer, findsNothing);
    await _expectPainted(tester);

    // La portada sale de pantalla y vuelve (lista que se desplaza), sin caché
    // en memoria: lo que la sirve es el disco, que no depende de la URL.
    await tester.pumpWidget(const SizedBox.shrink());
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: h.container,
        child: _Root(disableAnimations: false, child: _cover(_idA)),
      ),
    );
    await _tick(tester);
    await _tick(tester, const Duration(milliseconds: 100));
    await _expectPainted(tester);
    expect(h.client.urls, hasLength(1), reason: 'sale del disco');
    expect(_shimmer, findsNothing);
  });

  testWidgets('5. al reabrir el canal se relee el lote de pending (R-M4)', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _mount(tester, child: _cover(_idA));
    h.store.mergeAll(<ServerArtwork>[
      _artwork(_idA, ServerArtworkState.pending),
      _artwork(_idB, ServerArtworkState.pending),
      _artwork(
        'aaaaaaaa-0000-0000-0000-000000000000',
        ServerArtworkState.available,
      ),
    ]);
    h.tickets.reply = (List<String> ids) => <ServerArtwork>[
      _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
    ];
    await _tick(tester);
    expect(find.text('GR'), findsOneWidget);
    expect(h.tickets.calls, isEmpty);

    h.emit(_hello);
    await _tick(tester, const Duration(milliseconds: 50));

    expect(h.tickets.calls, hasLength(1));
    expect(h.tickets.calls.single.toSet(), <String>{_idA, _idB});
    // Lo que la relectura trajo llega a la portada.
    expect(_blurhashLayer, findsOneWidget);

    h.emit(_hello);
    await _tick(tester, const Duration(milliseconds: 50));
    expect(h.tickets.calls, hasLength(2), reason: 'cada reapertura relee');
  });

  testWidgets('6. un 404 pending con Retry-After 5 no borra lo cacheado ni '
      'reintenta antes de tiempo', (WidgetTester tester) async {
    DateTime clock = DateTime.utc(2026, 10, 26, 10);
    final _Harness h = await _mount(
      tester,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[_cover(_idA), _cover(_idB)],
      ),
      now: () => clock,
    );
    // A ya está en disco; B no, y el servidor la tiene pendiente.
    // Directamente en disco: la cola interna de `write` nace en la zona falsa.
    await tester.runAsync(
      () => File('${_cacheDirectory.path}/$_idA-p1').writeAsBytes(_png),
    );
    h.client.respond = (_) => const ArtworkPending(Duration(seconds: 5));
    h.store.mergeAll(<ServerArtwork>[
      _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      _artwork(_idB, ServerArtworkState.available, blurhash: _blurhash),
    ]);
    await _tick(tester);
    await _tick(tester, const Duration(milliseconds: 200));

    expect(h.client.urls, hasLength(1), reason: 'A salió del disco');
    expect(h.client.urls.single, contains(_idB));
    await _expectPainted(tester, reason: 'sólo A tiene portada');
    expect(File('${_cacheDirectory.path}/$_idA-p1').existsSync(), isTrue);

    final ArtworkLoader loader = h.container.read(artworkLoaderProvider)!;
    clock = clock.add(const Duration(seconds: 4));
    final ArtworkLoadResult early = (await tester.runAsync(
      () => loader.load(_idB, 'p1'),
    ))!;
    expect(early, isA<ArtworkPending>());
    expect(h.client.urls, hasLength(1), reason: 'a los 4 s no se reintenta');
    expect(File('${_cacheDirectory.path}/$_idA-p1').existsSync(), isTrue);

    clock = clock.add(const Duration(seconds: 1));
    await tester.runAsync(() => loader.load(_idB, 'p1'));
    expect(h.client.urls, hasLength(2), reason: 'a los 5 s sí');
    expect(File('${_cacheDirectory.path}/$_idA-p1').existsSync(), isTrue);
  });

  group('7. peticion de bytes y reintentos (CF1, R-H1, R-H2)', () {
    const ArtworkLoadResult pending5 = ArtworkPending(Duration(seconds: 5));
    DateTime clock = DateTime.utc(2026, 10, 26, 10);

    setUp(() => clock = DateTime.utc(2026, 10, 26, 10));

    /// El reloj del cargador (`Retry-After`) avanza junto al falso.
    Future<void> advance(WidgetTester tester, Duration by) async {
      clock = clock.add(by);
      await _tick(tester, by);
    }

    Future<_Harness> mountCover(
      WidgetTester tester, {
      bool channelOpen = false,
      Widget? child,
    }) => _mount(
      tester,
      child: child ?? _cover(_idA),
      now: () => clock,
      channelOpen: channelOpen,
    );

    testWidgets('sin canal, una pending pide los bytes, reintenta a los 5 s '
        'y para a los 3 intentos', (WidgetTester tester) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => pending5;
      h.store.merge(
        _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
      );
      await _tick(tester);
      expect(h.client.urls, hasLength(1), reason: 'pide sin esperar al evento');

      await advance(tester, const Duration(seconds: 4));
      expect(h.client.urls, hasLength(1), reason: 'a los 4 s aun no');
      await advance(tester, const Duration(seconds: 1));
      expect(h.client.urls, hasLength(2), reason: 'a los 5 s, segundo intento');
      await advance(tester, const Duration(seconds: 5));
      expect(h.client.urls, hasLength(3), reason: 'tercer intento');
      await advance(tester, const Duration(seconds: 30));
      expect(h.client.urls, hasLength(3), reason: 'tope de 3 intentos');
      expect(_blurhashLayer, findsOneWidget, reason: 'el BlurHash se queda');
    });

    testWidgets('con canal abierto, una pending hace una sola peticion a los '
        '5 s', (WidgetTester tester) async {
      final _Harness h = await mountCover(tester, channelOpen: true);
      h.client.respond = (_) => pending5;
      h.store.merge(_artwork(_idA, ServerArtworkState.pending));
      await _tick(tester);
      await advance(tester, const Duration(milliseconds: 4900));
      expect(h.client.urls, isEmpty, reason: 'espera al evento');

      await advance(tester, const Duration(milliseconds: 200));
      expect(h.client.urls, hasLength(1), reason: 'respaldo a los 5 s');
      await advance(tester, const Duration(seconds: 60));
      expect(h.client.urls, hasLength(1), reason: 'una sola, sin reintento');
    });

    for (final bool channelOpen in <bool>[false, true]) {
      testWidgets('un id virtual pending sin url ni BlurHash (canal '
          '${channelOpen ? 'abierto' : 'cerrado'}) pinta iniciales, no pide '
          'bytes ni brilla, y al pasar a available carga la portada', (
        WidgetTester tester,
      ) async {
        final _Harness h = await mountCover(tester, channelOpen: channelOpen);
        h.store.merge(
          const ServerArtwork(
            artworkId: _idA,
            state: ServerArtworkState.pending,
          ),
        );
        await _tick(tester);
        await advance(tester, const Duration(seconds: 6));

        expect(h.client.urls, isEmpty, reason: 'ninguna peticion de bytes');
        expect(
          _CountingLoader.loadCalls,
          0,
          reason: 'ni se llama al cargador',
        );
        expect(find.text('GR'), findsOneWidget);
        expect(_blurhashLayer, findsNothing);
        expect(_shimmer, findsNothing);
        expect(_paintedCover, findsNothing);
        // Sin respaldo ni reintento: ningun fotograma ni temporizador vivo
        // (el final de la prueba falla si queda un Timer pendiente).
        expect(tester.binding.hasScheduledFrame, isFalse);

        h.emit(
          ArtworkChangedEvent(<ServerArtwork>[
            _artwork(_idA, ServerArtworkState.available),
          ]),
        );
        await _tick(tester);
        expect(h.client.urls, hasLength(1));
        await _expectPainted(tester);
      });
    }

    testWidgets('al pasar a available por el almacen o por el canal, carga '
        'enseguida', (WidgetTester tester) async {
      final _Harness h = await mountCover(tester, channelOpen: true);
      h.store.merge(_artwork(_idA, ServerArtworkState.pending));
      await _tick(tester);
      expect(h.client.urls, isEmpty);

      h.emit(
        ArtworkChangedEvent(<ServerArtwork>[
          _artwork(_idA, ServerArtworkState.available),
        ]),
      );
      await _tick(tester);
      expect(h.client.urls, hasLength(1));
      await _expectPainted(tester);
    });

    testWidgets('un 429 reintenta tras Retry-After y pinta la portada', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => const ArtworkRateLimited(Duration(seconds: 7));
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      expect(h.client.urls, hasLength(1));
      h.client.respond = (_) => ArtworkBytes(_png);

      await advance(tester, const Duration(seconds: 6));
      expect(h.client.urls, hasLength(1), reason: 'a los 6 s aun no');
      expect(_blurhashLayer, findsOneWidget);
      await advance(tester, const Duration(seconds: 1));
      expect(h.client.urls, hasLength(2), reason: 'a los 7 s reintenta');
      await _expectPainted(tester);
    });

    testWidgets('un ticket renovado tras un fallo recarga sin esperar', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => const ArtworkUnauthorized();
      h.store.merge(_artwork(_idA, ServerArtworkState.available));
      await _tick(tester);
      expect(h.client.urls, hasLength(1));
      expect(h.client.urls.single, contains('ticket=t1'));

      h.client.respond = (_) => ArtworkBytes(_png);
      h.emit(
        ArtworkChangedEvent(<ServerArtwork>[
          _artwork(_idA, ServerArtworkState.available, ticket: 2),
        ]),
      );
      await _tick(tester);
      expect(h.client.urls, hasLength(2), reason: 'sin esperar al reintento');
      expect(h.client.urls.last, contains('ticket=t2'));
      await _expectPainted(tester);
      // El 401 también encoló una renovación (CF5): se deja vencer el retraso.
      await _tick(tester, const Duration(milliseconds: 300));
    });

    testWidgets('al desmontar se cancelan los reintentos', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => pending5;
      h.store.merge(_artwork(_idA, ServerArtworkState.pending));
      await _tick(tester);
      expect(h.client.urls, hasLength(1));

      await tester.pumpWidget(const SizedBox.shrink());
      await advance(tester, const Duration(seconds: 30));
      expect(h.client.urls, hasLength(1));
    });

    testWidgets('un reintento no reinicia el brillo', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => const ArtworkPending(Duration(seconds: 3));
      h.store.merge(
        _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
      );
      await _tick(tester);
      expect(h.client.urls, hasLength(1));

      // D-250: el segundo intento cae dentro de la ventana de 0,3 a 5 s y el
      // brillo sigue; el tercero cae fuera y no lo reenciende.
      await advance(tester, const Duration(milliseconds: 2500));
      expect(_shimmer, findsOneWidget, reason: 'el pending no lo apaga');
      await advance(tester, const Duration(milliseconds: 1000));
      expect(h.client.urls, hasLength(2));
      expect(_shimmer, findsOneWidget, reason: 'a 3,5 s aún dentro del tope');
      await advance(tester, const Duration(milliseconds: 3000));
      expect(h.client.urls, hasLength(3));
      expect(_shimmer, findsNothing, reason: 'pasado el tope de 5 s');
      await advance(tester, const Duration(milliseconds: 500));
      expect(_shimmer, findsNothing, reason: 'el reintento no lo reinicia');
      expect(_blurhashLayer, findsOneWidget);
    });

    testWidgets('sin canal, un 404 pending a ~0,1 s no apaga el brillo hasta '
        'el tope y la portada se pinta al llegar los bytes', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      h.client.respond = (_) => const ArtworkPending(Duration(seconds: 7));
      h.store.merge(
        _artwork(_idA, ServerArtworkState.pending, blurhash: _blurhash),
      );
      await advance(tester, const Duration(milliseconds: 100));
      expect(h.client.urls, hasLength(1));
      await advance(tester, const Duration(milliseconds: 900));
      expect(_shimmer, findsOneWidget, reason: 'a 1 s sigue brillando');
      await advance(tester, const Duration(milliseconds: 4300));
      expect(_shimmer, findsNothing, reason: 'a 5,3 s ya paso el tope');
      expect(_blurhashLayer, findsOneWidget);

      h.client.respond = (_) => ArtworkBytes(_png);
      await advance(tester, const Duration(milliseconds: 1900));
      expect(h.client.urls, hasLength(2));
      await _expectPainted(tester);
    });

    testWidgets('un resultado terminal apaga el brillo de inmediato', (
      WidgetTester tester,
    ) async {
      final _Harness h = await mountCover(tester);
      final Completer<ArtworkLoadResult> answer =
          Completer<ArtworkLoadResult>();
      h.client.respond = (_) => answer.future;
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await advance(tester, const Duration(milliseconds: 500));
      expect(_shimmer, findsOneWidget);

      answer.complete(const ArtworkUnavailable());
      await _tick(tester);
      expect(_shimmer, findsNothing, reason: 'terminal: para al instante');
      expect(_blurhashLayer, findsOneWidget);
    });
  });

  group('8. renovacion de tickets que caducan (CF5, R-M3)', () {
    // El ticket 1 caduca a las 13:00 UTC; renovado (ticket 3) a las 15:00.
    final DateTime nearExpiry = DateTime.utc(2026, 10, 26, 12, 30);

    List<ServerArtwork> renewedTickets(List<String> ids, {int ticket = 3}) =>
        <ServerArtwork>[
          for (final String id in ids)
            _artwork(id, ServerArtworkState.available, ticket: ticket),
        ];

    Widget twoCovers() => Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[_cover(_idA), _cover(_idB)],
    );

    testWidgets('un ticket que caduca pronto, en varias portadas a la vez, '
        'pide un unico lote', (WidgetTester tester) async {
      _renewalNow = nearExpiry;
      final _Harness h = await _mount(tester, child: twoCovers());
      h.tickets.reply = renewedTickets;
      h.store.mergeAll(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
        _artwork(_idB, ServerArtworkState.available, blurhash: _blurhash),
      ]);
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));

      expect(h.tickets.calls, hasLength(1));
      expect(h.tickets.calls.single.toSet(), <String>{_idA, _idB});
      expect(h.store.lookup(_idA)!.urlTemplate, contains('ticket=t3'));
    });

    testWidgets('un ticket vigente no renueva nada', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _mount(tester, child: twoCovers());
      h.store.mergeAll(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.available),
        _artwork(_idB, ServerArtworkState.available),
      ]);
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));

      expect(h.tickets.calls, isEmpty);
    });

    testWidgets('un 401 renueva una vez y la recarga con el ticket nuevo '
        'pinta la portada', (WidgetTester tester) async {
      final _Harness h = await _mount(tester, child: _cover(_idA));
      h.client.respond = (String url) => url.contains('ticket=t2')
          ? ArtworkBytes(_png)
          : const ArtworkUnauthorized();
      h.tickets.reply = (List<String> ids) =>
          renewedTickets(ids, ticket: 2);
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));

      expect(h.tickets.calls, <List<String>>[
        <String>[_idA],
      ]);
      expect(h.client.urls, hasLength(2));
      expect(h.client.urls.last, contains('ticket=t2'));
      await _expectPainted(tester);
    });

    testWidgets('N5: un 401 con una renovacion lenta no reintenta con el '
        'ticket viejo y carga al llegar el nuevo', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _mount(tester, child: _cover(_idA));
      h.client.respond = (String url) => url.contains('ticket=t2')
          ? ArtworkBytes(_png)
          : const ArtworkUnauthorized();
      h.tickets.latency = const Duration(seconds: 8);
      h.tickets.reply = (List<String> ids) =>
          renewedTickets(ids, ticket: 2);
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));
      expect(h.tickets.calls, hasLength(1), reason: 'la renovacion esta en vuelo');

      await _tick(tester, const Duration(seconds: 7));
      expect(h.client.urls, hasLength(1), reason: 'sin reintento con t1');
      expect(h.client.urls.single, contains('ticket=t1'));

      await _tick(tester, const Duration(seconds: 2));
      await _tick(tester);
      expect(h.client.urls, hasLength(2));
      expect(h.client.urls.last, contains('ticket=t2'));
      await _expectPainted(tester);
    });

    testWidgets('N6: el fallo de la portada anterior no gasta el cupo de la '
        'nueva', (WidgetTester tester) async {
      final _Harness h = await _mount(tester, child: _cover(_idA));
      final Completer<ArtworkLoadResult> aReply =
          Completer<ArtworkLoadResult>();
      h.client.respond = (String url) =>
          url.contains(_idA) ? aReply.future : Completer<ArtworkLoadResult>().future;
      h.store.mergeAll(<ServerArtwork>[
        _artwork(_idA, ServerArtworkState.available),
        _artwork(_idB, ServerArtworkState.available),
      ]);
      await _tick(tester);
      expect(h.client.urls, hasLength(1));
      expect(h.client.urls.single, contains(_idA));

      // El fallo de A llega justo cuando la fila pasa a ser la portada B.
      // Nota: `Image` limpia su error al cambiar de proveedor, asi que esta
      // prueba no se pone roja sin la epoca; es una guarda de comportamiento.
      aReply.complete(const ArtworkRateLimited(Duration(seconds: 5)));
      await tester.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 50)),
      );
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: _Root(disableAnimations: false, child: _cover(_idB)),
        ),
      );
      await _tick(tester);
      await _tick(tester, const Duration(seconds: 12));

      expect(
        h.client.urls.where((String u) => u.contains(_idA)),
        hasLength(1),
        reason: 'A no se vuelve a pedir',
      );
      expect(
        h.client.urls.where((String u) => u.contains(_idB)),
        hasLength(1),
        reason: 'B sigue en su primera peticion; nada la reintenta',
      );
    });

    testWidgets('un segundo 401 tras renovar no vuelve a renovar y deja el '
        'BlurHash', (WidgetTester tester) async {
      final _Harness h = await _mount(tester, child: _cover(_idA));
      h.client.respond = (_) => const ArtworkUnauthorized();
      h.tickets.reply = (List<String> ids) =>
          renewedTickets(ids, ticket: 2);
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));
      await _tick(tester, const Duration(seconds: 30));

      expect(h.tickets.calls, hasLength(1));
      expect(h.client.urls, hasLength(2), reason: 'ticket 1 y ticket 2');
      expect(_blurhashLayer, findsOneWidget);
      expect(_paintedCover, findsNothing);
    });

    testWidgets('una portada que ya esta en disco no vuelve a pedir bytes '
        'tras la renovacion', (WidgetTester tester) async {
      _renewalNow = nearExpiry;
      final _Harness h = await _mount(tester, child: _cover(_idA));
      await tester.runAsync(
        () => File('${_cacheDirectory.path}/$_idA-p1').writeAsBytes(_png),
      );
      h.tickets.reply = renewedTickets;
      h.store.merge(
        _artwork(_idA, ServerArtworkState.available, blurhash: _blurhash),
      );
      await _tick(tester);
      await _tick(tester, const Duration(milliseconds: 400));

      expect(h.tickets.calls, hasLength(1));
      expect(h.store.lookup(_idA)!.urlTemplate, contains('ticket=t3'));
      expect(h.client.urls, isEmpty);
      await _expectPainted(tester);
    });
  });
}
