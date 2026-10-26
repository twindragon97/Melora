// Pruebas del brillo de las portadas (M27 C6, m27-artwork §3.6): aparece a los
// 300 ms, se apaga al llegar la portada o a los 5 s, no existe con movimiento
// reducido y comparte un solo reloj por lista.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/artwork_provider.dart';
import 'package:melora_client/ui/artwork_shimmer.dart';
import 'package:melora_client/ui/blurhash_image.dart';

const String _id = '11111111-2222-3333-4444-555555555555';
const String _darkHash = 'LEHV6nWB2yk8pyo0adR*.7kCMdnj';

/// BlurHash de un blanco liso: componente continua `TSUA` (0xFFFFFF) y todas
/// las alterna en cero (`fQ`).
final String _whiteHash = 'L0TSUA${'fQ' * 11}';

final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
);

const List<ArtworkProfile> _ladder = <ArtworkProfile>[
  ArtworkProfile(name: 'p1', maxPx: 192),
  ArtworkProfile(name: 'p2', maxPx: 320),
  ArtworkProfile(name: 'p5', maxPx: 1200),
];

class _FakeLoader implements ArtworkLoader {
  _FakeLoader(this.respond);

  final FutureOr<ArtworkLoadResult> Function() respond;

  @override
  Future<ArtworkLoadResult> load(String artworkId, String profile) async =>
      respond();

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

ServerArtwork _artwork(ServerArtworkState state, {String hash = _darkHash}) =>
    ServerArtwork(
      artworkId: _id,
      state: state,
      blurhash: hash,
      urlTemplate: 'http://x/artwork/$_id/{profile}',
    );

ProviderContainer _container(ServerArtwork artwork, _FakeLoader loader) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      artworkLoaderProvider.overrideWithValue(loader),
      artworkProfilesProvider.overrideWithValue(_ladder),
    ],
  );
  addTearDown(container.dispose);
  container.read(artworkStoreProvider.notifier).merge(artwork);
  return container;
}

Widget _wrap(
  ProviderContainer container,
  Widget child, {
  bool disableAnimations = false,
  TextDirection textDirection = TextDirection.ltr,
}) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: MeloraTheme.mobile(),
      builder: (BuildContext context, Widget? app) => Directionality(
        textDirection: textDirection,
        child: MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: app!,
        ),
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

/// La conversión del BlurHash y la decodificación son nativas y no avanzan con
/// el reloj falso: se les da tiempo real.
Future<void> _settle(WidgetTester tester) async {
  await tester.runAsync(
    () => Future<void>.delayed(const Duration(milliseconds: 150)),
  );
  await tester.pump();
}

ShimmerBandPainter _painter(WidgetTester tester, {int index = 0}) {
  final Iterable<CustomPaint> bands = tester.widgetList<CustomPaint>(
    find.byKey(shimmerBandKey),
  );
  return bands.elementAt(index).painter! as ShimmerBandPainter;
}

/// Monta una portada pendiente (sin portada que llegue) y deja pasar [elapsed].
Future<ProviderContainer> _pumpPending(
  WidgetTester tester, {
  String hash = _darkHash,
  bool disableAnimations = false,
  TextDirection textDirection = TextDirection.ltr,
}) async {
  final ProviderContainer container = _container(
    _artwork(ServerArtworkState.pending, hash: hash),
    // Una `pending` pide los bytes (§3.6); aqui la peticion queda en vuelo.
    _FakeLoader(() => Completer<ArtworkLoadResult>().future),
  );
  await tester.pumpWidget(
    _wrap(
      container,
      _cover,
      disableAnimations: disableAnimations,
      textDirection: textDirection,
    ),
  );
  await _settle(tester);
  return container;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
  });

  test('el BlurHash blanco de la prueba cuenta como claro y el otro no', () {
    expect(
      ArtworkShimmer.isLight(BlurHashDecoder.decode(_whiteHash)!.averageColor),
      isTrue,
    );
    expect(
      ArtworkShimmer.isLight(BlurHashDecoder.decode(_darkHash)!.averageColor),
      isFalse,
    );
  });

  group('cuándo aparece', () {
    testWidgets('no antes de 300 ms', (tester) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 299));

      expect(find.byKey(shimmerBandKey), findsNothing);
    });

    testWidgets('aparece pasados 300 ms si sigue pendiente', (tester) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 301));

      expect(find.byKey(shimmerBandKey), findsOneWidget);
    });

    testWidgets('available esperando los bytes también brilla', (tester) async {
      final Completer<ArtworkLoadResult> gate = Completer<ArtworkLoadResult>();
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.available),
        _FakeLoader(() => gate.future),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(milliseconds: 301));

      expect(find.byKey(shimmerBandKey), findsOneWidget);
    });

    testWidgets('una portada síncrona no lo muestra nunca', (tester) async {
      final _FakeLoader loader = _FakeLoader(() => ArtworkBytes(_png));
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.available),
        loader,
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
      await tester.pump(const Duration(seconds: 1));

      expect(
        find.byWidgetPredicate(
          (Widget w) => w is RawImage && w.key != blurhashLayerKey,
        ),
        findsOneWidget,
        reason: 'la portada está pintada: no es que no haya llegado',
      );
      expect(find.byKey(shimmerBandKey), findsNothing);
    });
  });

  group('cuándo se apaga', () {
    testWidgets('al llegar la portada', (tester) async {
      final Completer<ArtworkLoadResult> gate = Completer<ArtworkLoadResult>();
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.available),
        _FakeLoader(() => gate.future),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(shimmerBandKey), findsOneWidget);

      gate.complete(ArtworkBytes(_png));
      await _settle(tester);
      await tester.pump();

      expect(find.byKey(shimmerBandKey), findsNothing);
    });

    testWidgets('a los 5 s como mucho', (tester) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 400));
      expect(find.byKey(shimmerBandKey), findsOneWidget);

      await tester.pump(const Duration(milliseconds: 4500));
      expect(find.byKey(shimmerBandKey), findsOneWidget);

      await tester.pump(const Duration(milliseconds: 200));
      expect(find.byKey(shimmerBandKey), findsNothing);
      expect(
        find.byKey(blurhashLayerKey),
        findsOneWidget,
        reason: 'el BlurHash se queda quieto',
      );
    });

    testWidgets('pasar de pendiente a disponible no reinicia el tope de 5 s', (
      tester,
    ) async {
      final Completer<ArtworkLoadResult> gate = Completer<ArtworkLoadResult>();
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.pending),
        _FakeLoader(() => gate.future),
      );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(seconds: 3));
      expect(find.byKey(shimmerBandKey), findsOneWidget);

      container
          .read(artworkStoreProvider.notifier)
          .merge(_artwork(ServerArtworkState.available));
      await _settle(tester);
      await tester.pump(const Duration(milliseconds: 1900));
      expect(find.byKey(shimmerBandKey), findsOneWidget);

      await tester.pump(const Duration(milliseconds: 200));
      expect(find.byKey(shimmerBandKey), findsNothing);
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
    });

    testWidgets('otro artworkId en el mismo widget reinicia la ventana', (
      tester,
    ) async {
      const String otherId = '99999999-2222-3333-4444-555555555555';
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.pending),
        _FakeLoader(() => Completer<ArtworkLoadResult>().future),
      );
      container
          .read(artworkStoreProvider.notifier)
          .merge(
            const ServerArtwork(
              artworkId: otherId,
              state: ServerArtworkState.pending,
              blurhash: _darkHash,
              urlTemplate: 'http://x/artwork/$otherId/{profile}',
            ),
          );
      await tester.pumpWidget(_wrap(container, _cover));
      await _settle(tester);
      await tester.pump(const Duration(seconds: 6));
      expect(find.byKey(shimmerBandKey), findsNothing);

      await tester.pumpWidget(
        _wrap(
          container,
          const ArtworkImage.server(
            artworkId: otherId,
            fallbackText: 'Guns Roses',
            size: 96,
          ),
        ),
      );
      await _settle(tester);
      await tester.pump(const Duration(milliseconds: 400));

      expect(find.byKey(shimmerBandKey), findsOneWidget);
    });
  });

  group('movimiento reducido', () {
    testWidgets('disableAnimations: ningún brillo', (tester) async {
      await _pumpPending(tester, disableAnimations: true);
      await tester.pump(const Duration(seconds: 1));

      expect(find.byKey(shimmerBandKey), findsNothing);
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
    });

    testWidgets('reduceMotion de la plataforma: ningún brillo', (tester) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const FakeAccessibilityFeatures(reduceMotion: true);
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );
      await _pumpPending(tester);
      await tester.pump(const Duration(seconds: 1));

      expect(find.byKey(shimmerBandKey), findsNothing);
      expect(find.byKey(blurhashLayerKey), findsOneWidget);
    });
  });

  group('banda', () {
    testWidgets('sobre un BlurHash oscuro es blanca y suave', (tester) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 400));

      final ShimmerBandPainter painter = _painter(tester);
      expect(painter.isLightBackground, isFalse);
      expect(painter.bandColor.r, 1);
      expect(painter.bandColor.a, inInclusiveRange(0.2, 0.3));
    });

    testWidgets('sobre un BlurHash claro es oscura y más suave', (
      tester,
    ) async {
      await _pumpPending(tester, hash: _whiteHash);
      await tester.pump(const Duration(milliseconds: 400));

      final ShimmerBandPainter painter = _painter(tester);
      expect(painter.isLightBackground, isTrue);
      expect(painter.bandColor.r, 0);
      expect(painter.bandColor.a, lessThan(0.15));
    });

    testWidgets('LTR pinta sin reflejar; RTL refleja el eje horizontal', (
      tester,
    ) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 600));
      expect(find.byKey(shimmerBandKey), isNot(paints..scale(x: -1.0, y: 1.0)));

      await tester.pumpWidget(const SizedBox());
      await _pumpPending(tester, textDirection: TextDirection.rtl);
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 600));
      expect(_painter(tester).textDirection, TextDirection.rtl);
      expect(find.byKey(shimmerBandKey), paints..scale(x: -1.0, y: 1.0));
    });

    testWidgets('va fuera del árbol de accesibilidad', (tester) async {
      await _pumpPending(tester);
      await tester.pump(const Duration(milliseconds: 400));

      expect(
        find.ancestor(
          of: find.byKey(shimmerBandKey),
          matching: find.byType(ExcludeSemantics),
        ),
        findsWidgets,
      );
    });
  });

  group('reloj compartido', () {
    testWidgets('dos portadas en un ShimmerScope van en la misma fase', (
      tester,
    ) async {
      final ProviderContainer container = _container(
        _artwork(ServerArtworkState.pending),
        _FakeLoader(() => Completer<ArtworkLoadResult>().future),
      );
      await tester.pumpWidget(
        _wrap(
          container,
          const ShimmerScope(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [_cover, _cover],
            ),
          ),
        ),
      );
      await _settle(tester);
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pump(const Duration(milliseconds: 500));

      expect(find.byKey(shimmerBandKey), findsNWidgets(2));
      final ShimmerBandPainter first = _painter(tester);
      final ShimmerBandPainter second = _painter(tester, index: 1);
      expect(identical(first.progress, second.progress), isTrue);
      expect(first.progress.value, inExclusiveRange(0, 1));
    });
  });
}
