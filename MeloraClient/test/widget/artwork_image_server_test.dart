// Pruebas de `ArtworkImage.server` (M27 C5, m27-artwork §3.5): escalera de
// estados, fundido, movimiento reducido y elección de perfil.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/artwork_provider.dart';

const String _id = '11111111-2222-3333-4444-555555555555';
const String _blurhash = 'LEHV6nWB2yk8pyo0adR*.7kCMdnj';

/// PNG de 1 x 1 píxel.
final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
);

const List<ArtworkProfile> _ladder = <ArtworkProfile>[
  ArtworkProfile(name: 'p1', maxPx: 192),
  ArtworkProfile(name: 'p2', maxPx: 320),
  ArtworkProfile(name: 'p3', maxPx: 480),
  ArtworkProfile(name: 'p4', maxPx: 720),
  ArtworkProfile(name: 'p5', maxPx: 1200),
];

class _FakeLoader implements ArtworkLoader {
  _FakeLoader(this.respond);

  FutureOr<ArtworkLoadResult> Function(String id, String profile) respond;
  final List<String> requestedProfiles = <String>[];

  @override
  Future<ArtworkLoadResult> load(String artworkId, String profile) async {
    requestedProfiles.add(profile);
    return respond(artworkId, profile);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

ArtworkLoadResult _okPng(String id, String profile) => ArtworkBytes(_png);

ServerArtwork _artwork(
  ServerArtworkState state, {
  String? blurhash = _blurhash,
}) => ServerArtwork(
  artworkId: _id,
  state: state,
  blurhash: blurhash,
  urlTemplate: 'http://x/artwork/$_id/{profile}',
);

ProviderContainer _container({
  required _FakeLoader loader,
  ServerArtwork? artwork,
  List<ArtworkProfile> profiles = _ladder,
}) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      artworkLoaderProvider.overrideWithValue(loader),
      artworkProfilesProvider.overrideWithValue(profiles),
    ],
  );
  addTearDown(container.dispose);
  if (artwork != null) {
    container.read(artworkStoreProvider.notifier).merge(artwork);
  }
  return container;
}

Widget _wrap(
  ProviderContainer container,
  Widget child, {
  bool disableAnimations = false,
}) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: MeloraTheme.mobile(),
      builder: (BuildContext context, Widget? app) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(disableAnimations: disableAnimations),
        child: app!,
      ),
      home: Scaffold(body: Center(child: child)),
    ),
  );
}

const Widget _cover = ArtworkImage.server(
  artworkId: _id,
  fallbackText: 'Guns Roses',
  size: 96,
);

/// La conversión del BlurHash y la decodificación de la imagen son nativas y
/// no avanzan con el reloj falso: se les da tiempo real.
Future<void> _settle(WidgetTester tester) async {
  await tester.runAsync(
    () => Future<void>.delayed(const Duration(milliseconds: 150)),
  );
  await tester.pump();
}

/// La portada pintada: un `RawImage` que no es la capa del BlurHash.
Finder _coverImages() => find.byWidgetPredicate(
  (Widget widget) => widget is RawImage && widget.key != blurhashLayerKey,
);

double _fadeOpacity(WidgetTester tester) => tester
    .renderObject<RenderAnimatedOpacity>(find.byType(AnimatedOpacity))
    .opacity
    .value;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  // La caché de imágenes es global: una portada cargada por una prueba haría
  // «síncrona» la siguiente y taparía el fundido.
  setUp(() {
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
  });

  group('escalera de estados', () {
    testWidgets('id desconocido: iniciales, sin BlurHash ni imagen', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(find.text('GR'), findsOneWidget);
      expect(find.byKey(blurhashLayerKey), findsNothing);
      expect(find.byType(Image), findsNothing);
    });

    testWidgets('pending sin BlurHash: iniciales', (tester) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.pending, blurhash: null),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(find.text('GR'), findsOneWidget);
      expect(find.byKey(blurhashLayerKey), findsNothing);
    });

    testWidgets('pending con BlurHash: BlurHash en lugar de las iniciales', (
      tester,
    ) async {
      final _FakeLoader loader = _FakeLoader(
        (_, _) => const ArtworkPending(Duration(seconds: 5)),
      );
      final ProviderContainer container = _container(
        loader: loader,
        artwork: _artwork(ServerArtworkState.pending),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(find.byKey(blurhashLayerKey), findsOneWidget);
      expect(find.text('GR'), findsNothing);
      expect(loader.requestedProfiles, hasLength(1), reason: 'pide los bytes');
      expect(
        find.byWidgetPredicate(
          (Widget w) => w is RawImage && w.key != blurhashLayerKey,
        ),
        findsNothing,
        reason: 'el 404 deja el BlurHash, sin portada',
      );
    });

    testWidgets('available: BlurHash primero y luego la portada con fundido', (
      tester,
    ) async {
      final Completer<ArtworkLoadResult> gate = Completer<ArtworkLoadResult>();
      final ProviderContainer container = _container(
        loader: _FakeLoader((_, _) => gate.future),
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      // Esperando los bytes: el BlurHash y ninguna portada visible.
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
      expect(find.byType(AnimatedOpacity), findsNothing);

      gate.complete(ArtworkBytes(_png));
      await _settle(tester);
      await tester.pump();

      expect(find.byType(AnimatedOpacity), findsOneWidget);
      expect(_fadeOpacity(tester), lessThan(1));
      await tester.pump(const Duration(milliseconds: 100));
      expect(_fadeOpacity(tester), inExclusiveRange(0, 1));
      await tester.pump(artworkFadeDuration);
      expect(_fadeOpacity(tester), 1);
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
    });

    testWidgets('pending pasados 5 s: el BlurHash sigue quieto', (
      tester,
    ) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.pending),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(seconds: 6));

      expect(find.byKey(blurhashLayerKey), findsOneWidget);
      expect(find.text('GR'), findsNothing);
    });

    testWidgets('fallo de la imagen: el BlurHash se queda, no vuelven las '
        'iniciales', (tester) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader((_, _) => const ArtworkFailed('boom')),
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(seconds: 6));

      expect(find.byKey(blurhashLayerKey), findsOneWidget);
      expect(find.text('GR'), findsNothing);
      expect(find.byType(AnimatedOpacity), findsNothing);
    });

    testWidgets('un fallo no se queda en la caché de imágenes: al volver a '
        'montar la portada se carga (N1)', (tester) async {
      final _FakeLoader loader = _FakeLoader(
        (_, _) => const ArtworkFailed('boom'),
      );
      final ProviderContainer container = _container(
        loader: loader,
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      expect(_coverImages(), findsNothing);
      final int requestsAfterFailure = loader.requestedProfiles.length;
      expect(requestsAfterFailure, greaterThan(0));

      // Sin `imageCache.clear()`: lo que importa es lo que quedó en la caché.
      await tester.pumpWidget(_wrap(container, const SizedBox()));
      loader.respond = _okPng;
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(loader.requestedProfiles.length, greaterThan(requestsAfterFailure));
      expect(_coverImages(), findsOneWidget);
    });

    testWidgets('unavailable sin BlurHash: iniciales', (tester) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.unavailable, blurhash: null),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(find.text('GR'), findsOneWidget);
      expect(find.byType(Image), findsNothing);
    });

    testWidgets('unavailable con BlurHash: BlurHash quieto', (tester) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.unavailable),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(find.byKey(blurhashLayerKey), findsOneWidget);
      expect(find.text('GR'), findsNothing);
      expect(find.byType(Image), findsNothing);
    });

    testWidgets('sin perfiles publicados no se pide ninguna imagen', (
      tester,
    ) async {
      final _FakeLoader loader = _FakeLoader(_okPng);
      final ProviderContainer container = _container(
        loader: loader,
        artwork: _artwork(ServerArtworkState.available),
        profiles: const <ArtworkProfile>[],
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);

      expect(loader.requestedProfiles, isEmpty);
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
    });
  });

  group('fundido y movimiento reducido', () {
    testWidgets('carga síncrona desde la caché de imágenes: sin fundido', (
      tester,
    ) async {
      final _FakeLoader loader = _FakeLoader(_okPng);
      final ProviderContainer container = _container(
        loader: loader,
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(_wrap(container, const SizedBox()));
      final BuildContext context = tester.element(find.byType(SizedBox));
      await tester.runAsync(
        () => precacheImage(
          ArtworkImageProvider(artworkId: _id, profile: 'p2', loader: loader),
          context,
        ),
      );

      await tester.pumpWidget(_wrap(container, _cover));
      await tester.pump();

      expect(find.byType(Image), findsOneWidget);
      // La portada ya está pintada (sin esto el "sin
      // fundido" sería cierto también antes de que llegue la imagen).
      expect(_coverImages(), findsOneWidget);
      expect(find.byType(AnimatedOpacity), findsNothing);
    });

    testWidgets('disableAnimations: la portada sale en seco', (tester) async {
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(
        _wrap(container, _cover, disableAnimations: true),
      );
      await _settle(tester);
      await tester.pump();

      expect(find.byType(Image), findsOneWidget);
      // La portada ya está pintada (sin esto el "sin
      // fundido" sería cierto también antes de que llegue la imagen).
      expect(_coverImages(), findsOneWidget);
      expect(find.byType(AnimatedOpacity), findsNothing);
    });

    testWidgets('reduceMotion de la plataforma: la portada sale en seco', (
      tester,
    ) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      final ProviderContainer container = _container(
        loader: _FakeLoader(_okPng),
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump();

      expect(find.byType(Image), findsOneWidget);
      // La portada ya está pintada (sin esto el "sin
      // fundido" sería cierto también antes de que llegue la imagen).
      expect(_coverImages(), findsOneWidget);
      expect(find.byType(AnimatedOpacity), findsNothing);
    });
  });

  group('perfil', () {
    test('pickArtworkProfile: menor que cubre lado x dpr, o el mayor', () {
      expect(pickArtworkProfile(const <ArtworkProfile>[], 96, 2), isNull);
      expect(pickArtworkProfile(_ladder, 96, 1)!.name, 'p1');
      expect(pickArtworkProfile(_ladder, 96, 2)!.name, 'p1');
      expect(pickArtworkProfile(_ladder, 96, 3)!.name, 'p2');
      expect(pickArtworkProfile(_ladder, 300, 1)!.name, 'p2');
      expect(pickArtworkProfile(_ladder, 300, 2)!.name, 'p4');
      expect(pickArtworkProfile(_ladder, 300, 3)!.name, 'p5');
      expect(pickArtworkProfile(_ladder, 600, 3)!.name, 'p5');
      expect(
        pickArtworkProfile(_ladder.reversed.toList(), 300, 2)!.name,
        'p4',
        reason: 'no depende del orden recibido',
      );
    });

    Future<String> requested(
      WidgetTester tester, {
      required double size,
      required double devicePixelRatio,
    }) async {
      // Sin esto, un perfil ya cargado sale de la caché de imágenes y no llega
      // al cargador.
      PaintingBinding.instance.imageCache.clear();
      tester.view.devicePixelRatio = devicePixelRatio;
      addTearDown(tester.view.resetDevicePixelRatio);
      final _FakeLoader loader = _FakeLoader(_okPng);
      final ProviderContainer container = _container(
        loader: loader,
        artwork: _artwork(ServerArtworkState.available),
      );
      await tester.pumpWidget(
        _wrap(
          container,
          ArtworkImage.server(artworkId: _id, fallbackText: 'GR', size: size),
        ),
      );
      await _settle(tester);
      final String profile = loader.requestedProfiles.first;
      // Desmonta el árbol: la siguiente llamada usa otro contenedor.
      await tester.pumpWidget(const SizedBox());
      return profile;
    }

    testWidgets('miniatura de fila (96) a dpr 1, 2 y 3', (tester) async {
      expect(await requested(tester, size: 96, devicePixelRatio: 1), 'p1');
      expect(await requested(tester, size: 96, devicePixelRatio: 2), 'p1');
      expect(await requested(tester, size: 96, devicePixelRatio: 3), 'p2');
    });

    testWidgets('portada grande (300) a dpr 1, 2 y 3', (tester) async {
      expect(await requested(tester, size: 300, devicePixelRatio: 1), 'p2');
      expect(await requested(tester, size: 300, devicePixelRatio: 2), 'p4');
      expect(await requested(tester, size: 300, devicePixelRatio: 3), 'p5');
    });
  });
}
