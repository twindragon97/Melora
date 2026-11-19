// M24d C7-4a: «Compare» de artistas en móvil (03c y 03d).
//
// Las vistas previas salen de `fromJson` sobre la forma que emite el servidor.
// La preselección la propone el servidor (`suggested_survivor_id`): las pruebas
// dan una respuesta donde el sugerido tiene MENOS pistas, que es lo que
// distingue leer del servidor de re-derivar el criterio en el cliente.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart' hide testWidgets;
import 'package:flutter_test/flutter_test.dart' as flutter_test;
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_merge_compare_artists_view.dart';
import 'package:melora_client/state/admin_duplicate_artists.dart';
import 'package:melora_client/state/admin_duplicates.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

/// Todas las pruebas de aquí leen el árbol de semántica: el asa se libera
/// dentro del cuerpo, porque la comprobación de fin de prueba corre antes que
/// los `addTearDown`.
void testWidgets(String description, Future<void> Function(WidgetTester) body) {
  flutter_test.testWidgets(description, (WidgetTester tester) async {
    final SemanticsHandle semantics = tester.ensureSemantics();
    try {
      await body(tester);
    } finally {
      semantics.dispose();
    }
  });
}

class _Session extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.catalogCorrect},
  );
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

const String _youtube = 'UCl6dX0Pz-Gnr1';
const String _mbid = 'eeb1195b-f213-4ce1-b28c-8565211f8e43';
const String _otherMbid = '9282c8b4-ca0b-4c6b-b7e3-4f7762dfc4d6';

DuplicateArtistPair _pair() => DuplicateArtistPair.fromJson(<String, dynamic>{
  'pair_key': '${_id(1)}:${_id(2)}',
  'a': <String, dynamic>{
    'id': _id(1),
    'name': "Guns N' Roses",
    'artwork': null,
  },
  'b': <String, dynamic>{
    'id': _id(2),
    'name': "Guns N' Roses",
    'artwork': null,
  },
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 0},
  ],
});

Map<String, dynamic> _detail(
  int n, {
  String? youtube,
  String? mbid,
  int tracks = 1,
  int albums = 0,
  String created = '2026-11-02T10:00:00+00:00',
}) => <String, dynamic>{
  'id': _id(n),
  'name': "Guns N' Roses",
  'artwork': null,
  'youtube_channel_id': youtube,
  'mbid': mbid,
  'track_count': tracks,
  'album_count': albums,
  'created_at': created,
};

class _Repo implements AdminDuplicatesRepository {
  Map<String, dynamic> a = _detail(
    1,
    youtube: _youtube,
    mbid: _mbid,
    tracks: 3,
    albums: 1,
    created: '2026-03-12T10:00:00+00:00',
  );
  Map<String, dynamic> b = _detail(2);
  int suggested = 1;
  bool blocked = false;
  ArtistMergePreviewResult? forcedResult;
  int previewCalls = 0;
  Completer<void>? gate;

  @override
  Future<ArtistMergePreviewResult> fetchArtistMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) async {
    previewCalls++;
    await gate?.future;
    final ArtistMergePreviewResult? forced = forcedResult;
    if (forced != null) {
      return forced;
    }
    final bool survivorIsB = survivorId == _id(2);
    return ArtistMergePreviewLoaded(
      ArtistMergePreview.fromJson(<String, dynamic>{
        'absorbed': survivorIsB ? a : b,
        'survivor': survivorIsB ? b : a,
        'audio_outcome': 'none',
        'cancels_download': false,
        'warnings': <String>[],
        'blocked': blocked,
        'suggested_survivor_id': _id(suggested),
      }),
    );
  }

  /// El controlador de la lista se carga al leerlo; vacía basta.
  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => const DuplicatesArtistPageLoaded(
    pairs: <DuplicateArtistPair>[],
    nextCursor: null,
    total: 0,
  );

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Una ruta de inicio con un botón que empuja la pantalla, para poder ver
/// que el «pop» ocurre.
Future<ProviderContainer> _open(WidgetTester tester, _Repo repo) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 1400);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    sessionControllerProvider.overrideWith(_Session.new),
    adminDuplicatesRepositoryProvider.overrideWithValue(repo),
    toastSchedulerProvider.overrideWithValue(
      (Duration _, void Function() _) {},
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Builder(
          builder: (BuildContext context) => TextButton(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (BuildContext _) =>
                    AdminMergeCompareArtistsView(pair: _pair()),
              ),
            ),
            child: const Text('open'),
          ),
        ),
      ),
    ),
  );
  final ProviderContainer container = ProviderScope.containerOf(
    tester.element(find.byType(MaterialApp)),
  );
  container.listen(adminDuplicateArtistsProvider, (_, _) {});
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  return container;
}

/// Si la columna `n` (por orden, 0 o 1) lleva «Keeps».
bool _keeps(WidgetTester tester, int column) {
  final Finder keeps = find.text('Keeps');
  expect(keeps, findsOneWidget);
  final double keepsX = tester.getCenter(keeps).dx;
  final double mid = tester.view.physicalSize.width / 2;
  return column == 0 ? keepsX < mid : keepsX > mid;
}

Finder _merge() => find.bySemanticsLabel('Merge');

void main() {
  group('03c · comparar artistas', () {
    testWidgets('pinta los dos lados, campo por campo', (tester) async {
      await _open(tester, _Repo());

      expect(find.text('Compare'), findsOneWidget);
      expect(
        find.text(
          'Catalog data only. Pick the one to keep; the other is merged into it.',
        ),
        findsOneWidget,
      );
      expect(find.text("Guns N' Roses"), findsNWidgets(2));
      expect(find.text('YOUTUBE MUSIC'), findsNWidgets(2));
      expect(find.text('MUSICBRAINZ'), findsNWidgets(2));
      expect(find.text('IN THE CATALOG'), findsNWidgets(2));
      expect(find.text('ADDED'), findsNWidgets(2));
      expect(find.text(_youtube), findsOneWidget);
      expect(find.text(_mbid), findsOneWidget);
      expect(find.text('3 tracks · 1 album'), findsOneWidget);
      expect(find.text('1 track · 0 albums'), findsOneWidget);
      expect(find.text('12 Mar 2026'), findsOneWidget);
      expect(find.text('2 Nov 2026'), findsOneWidget);
      expect(find.text('Keeps'), findsOneWidget);
      expect(find.text('Will be merged'), findsOneWidget);
      expect(find.text('Keep this one'), findsNWidgets(2));
      expect(find.text('Merge'), findsOneWidget);
      expect(find.text('Not a duplicate'), findsOneWidget);
      expect(
        find.text(
          'These artists have different MusicBrainz IDs, so they are '
          'different artists.',
        ),
        findsNothing,
      );
    });

    testWidgets('sin vínculos: los textos de ausencia', (tester) async {
      await _open(tester, _Repo());

      expect(find.text('No YouTube Music link'), findsOneWidget);
      expect(find.text('No MusicBrainz ID'), findsOneWidget);
    });

    testWidgets('singular y plural de pistas y álbumes, por separado', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..a = _detail(1, tracks: 1, albums: 2)
        ..b = _detail(2, tracks: 2, albums: 1);
      await _open(tester, repo);

      expect(find.text('1 track · 2 albums'), findsOneWidget);
      expect(find.text('2 tracks · 1 album'), findsOneWidget);
    });

    testWidgets('la preselección sigue al servidor, no al criterio derivado', (
      tester,
    ) async {
      // El lado B tiene menos pistas y ningún vínculo, pero el servidor lo
      // propone: es el que debe llevar «Keeps».
      final _Repo repo = _Repo()..suggested = 2;
      await _open(tester, repo);

      expect(_keeps(tester, 1), isTrue);
    });

    testWidgets('con la propuesta en el otro lado, «Keeps» se mueve', (
      tester,
    ) async {
      await _open(tester, _Repo());

      expect(_keeps(tester, 0), isTrue);
    });

    testWidgets('el admin cambia cuál se queda', (tester) async {
      await _open(tester, _Repo());
      expect(_keeps(tester, 0), isTrue);

      await tester.tap(find.text('Keep this one').last);
      await tester.pump();

      expect(_keeps(tester, 1), isTrue);
      expect(find.text('Will be merged'), findsOneWidget);

      await tester.tap(find.text('Keep this one').first);
      await tester.pump();
      expect(_keeps(tester, 0), isTrue);
    });

    testWidgets('«Merge» está habilitado cuando no hay bloqueo', (
      tester,
    ) async {
      await _open(tester, _Repo());

      expect(
        tester.getSemantics(_merge()),
        matchesSemantics(
          label: 'Merge',
          isButton: true,
          isEnabled: true,
          hasEnabledState: true,
          hasTapAction: true,
        ),
      );
    });
  });

  group('03d · bloqueado', () {
    testWidgets('el aviso y «Merge» deshabilitado pero presente', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..blocked = true
        ..a = _detail(1, youtube: _youtube, mbid: _mbid, tracks: 6, albums: 1)
        ..b = _detail(2, mbid: _otherMbid, tracks: 2);
      await _open(tester, repo);

      expect(
        find.text(
          'These artists have different MusicBrainz IDs, so they are '
          'different artists.',
        ),
        findsOneWidget,
      );
      expect(
        find.text(
          'Catalog data only. Pick the one to keep; the other is merged into '
          'it.',
        ),
        findsNothing,
      );
      expect(find.text('Merge'), findsOneWidget);
      expect(
        tester.getSemantics(_merge()),
        matchesSemantics(
          label: 'Merge',
          isButton: true,
          isEnabled: false,
          hasEnabledState: true,
        ),
      );
      expect(find.text('Not a duplicate'), findsOneWidget);
      // Misma forma que 03c: insignias y «Added» se mantienen.
      expect(find.text('Keeps'), findsOneWidget);
      expect(find.text('ADDED'), findsNWidgets(2));
    });
  });

  group('estados de carga', () {
    testWidgets('cargando: se ve la espera, sin «Merge»', (tester) async {
      final _Repo repo = _Repo()..gate = Completer<void>();
      await _open(tester, repo);

      expect(find.bySemanticsLabel('Loading the comparison'), findsOneWidget);
      expect(find.text('Merge'), findsNothing);
      expect(find.text('Keeps'), findsNothing);

      repo.gate!.complete();
      await tester.pump();
      await tester.pump();
      expect(find.text('Keeps'), findsOneWidget);
    });

    testWidgets('error: aviso y «Try again» que vuelve a pedir', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..forcedResult = const ArtistMergePreviewFailure();
      await _open(tester, repo);

      expect(
        find.text("Couldn't load the comparison. Nothing was changed."),
        findsOneWidget,
      );
      expect(find.text('Merge'), findsNothing);

      repo.forcedResult = null;
      await tester.tap(find.text('Try again'));
      await tester.pump();
      await tester.pump();

      expect(repo.previewCalls, 2);
      expect(find.text('Keeps'), findsOneWidget);
      expect(find.text('Try again'), findsNothing);
    });

    testWidgets('404: vuelve a la lista y marca el par', (tester) async {
      final _Repo repo = _Repo()..forcedResult = const ArtistMergePreviewGone();
      final ProviderContainer container = await _open(tester, repo);
      await tester.pumpAndSettle();

      expect(find.text('Compare'), findsNothing);
      expect(find.text('open'), findsOneWidget);
      expect(
        container
            .read(adminDuplicateArtistsProvider)
            .marks['${_id(1)}:${_id(2)}'],
        DuplicateMark.changed,
      );
    });
  });
}
