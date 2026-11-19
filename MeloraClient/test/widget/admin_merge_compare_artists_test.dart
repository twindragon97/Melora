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
    'track_count': 3,
  },
  'b': <String, dynamic>{
    'id': _id(2),
    'name': "Guns N' Roses",
    'artwork': null,
    'track_count': 1,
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
        // El servidor manda la RAZÓN o nada: `"mbid_conflict"` o `null`, nunca
        // un booleano (`merge_preview.py`: `blocked: str | None`).
        'blocked': blocked ? 'mbid_conflict' : null,
        'suggested_survivor_id': _id(suggested),
      }),
    );
  }

  int pairFetches = 0;

  /// Lo que contesta el merge; por defecto sale bien.
  MergeResult mergeResult = const MergeDone(
    mergeId: 'm1',
    survivorId: '',
    audioOutcome: MergeAudioOutcome.none,
    downloadCancelled: false,
  );
  Completer<void>? mergeGate;
  final List<({String absorbed, String survivor, String? reason})> merges =
      <({String absorbed, String survivor, String? reason})>[];
  final List<String> undoCalls = <String>[];

  @override
  Future<MergeResult> mergeArtists({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
    String? reason,
  }) async {
    merges.add((absorbed: absorbedId, survivor: survivorId, reason: reason));
    await mergeGate?.future;
    return mergeResult;
  }

  /// Lo que responde `undoMerge`. Por defecto «ocupado», que es lo que las
  /// pruebas del aviso necesitaban; la del refresco lo pone en «deshecho».
  MergeUndoResult undoResult = const MergeUndoBusy();

  @override
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) async {
    undoCalls.add(mergeId);
    return undoResult;
  }

  /// La lista tiene el par que se está comparando, para ver cómo sale.
  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    pairFetches++;
    return DuplicatesArtistPageLoaded(
      pairs: <DuplicateArtistPair>[_pair()],
      nextCursor: null,
      total: 1,
    );
  }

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

    testWidgets('el selector «Keep this one» no responde al toque', (
      tester,
    ) async {
      await _open(tester, _Repo()..blocked = true);
      expect(_keeps(tester, 0), isTrue);

      await tester.tap(find.text('Keep this one').last);
      await tester.pump();

      expect(_keeps(tester, 0), isTrue);
    });
  });

  group('04 · confirmar y fusionar', () {
    const String pairKey =
        '00000000-0000-0000-0000-000000000001:'
        '00000000-0000-0000-0000-000000000002';

    Finder sheetMerge() => find.text('Merge').last;

    Future<void> openSheet(WidgetTester tester) async {
      await tester.tap(find.text('Merge'));
      await tester.pumpAndSettle();
    }

    testWidgets('la hoja dice lo que pasa, con el texto de artistas', (
      tester,
    ) async {
      await _open(tester, _Repo());
      await openSheet(tester);

      expect(find.text('Merge these artists?'), findsOneWidget);
      expect(
        find.text(
          "Guns N' Roses (no links, 1 track) will be merged into "
          "Guns N' Roses (MusicBrainz and YouTube Music links, 3 tracks). "
          'Likes, follows and other listener data move to the one that '
          "stays. Nobody's data is shown to you.",
        ),
        findsOneWidget,
      );
      expect(find.textContaining('playlists'), findsNothing);
      expect(
        find.text(
          'You can undo this from Merge history. Changes listeners make after '
          'the merge are kept.',
        ),
        findsOneWidget,
      );
      expect(find.text('REASON (OPTIONAL)'), findsOneWidget);
      expect(find.text('0 / 500'), findsOneWidget);
      expect(find.text('Cancel'), findsOneWidget);
    });

    testWidgets('las cuatro formas de los vínculos, en cada lado', (
      tester,
    ) async {
      final Map<String, ({String? youtube, String? mbid})> shapes =
          <String, ({String? youtube, String? mbid})>{
            'no links': (youtube: null, mbid: null),
            'MusicBrainz link': (youtube: null, mbid: _mbid),
            'YouTube Music link': (youtube: _youtube, mbid: null),
            'MusicBrainz and YouTube Music links': (
              youtube: _youtube,
              mbid: _mbid,
            ),
          };
      for (final MapEntry<String, ({String? youtube, String? mbid})> shape
          in shapes.entries) {
        // Absorbido = b (1 pista) y superviviente = a (2 pistas, sin vínculos).
        final _Repo absorbedRepo = _Repo()
          ..a = _detail(1, tracks: 2)
          ..b = _detail(
            2,
            youtube: shape.value.youtube,
            mbid: shape.value.mbid,
          );
        await _open(tester, absorbedRepo);
        await openSheet(tester);
        expect(
          find.textContaining('(${shape.key}, 1 track) will be merged into'),
          findsOneWidget,
          reason: 'absorbido: ${shape.key}',
        );
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        await tester.pumpWidget(const SizedBox());

        // Y el superviviente, con otra cantidad de pistas.
        final _Repo survivorRepo = _Repo()
          ..a = _detail(
            1,
            youtube: shape.value.youtube,
            mbid: shape.value.mbid,
            tracks: 5,
          )
          ..b = _detail(2);
        await _open(tester, survivorRepo);
        await openSheet(tester);
        expect(
          find.textContaining('(${shape.key}, 5 tracks).'),
          findsOneWidget,
          reason: 'superviviente: ${shape.key}',
        );
        await tester.tap(find.text('Cancel'));
        await tester.pumpAndSettle();
        await tester.pumpWidget(const SizedBox());
      }
    });

    testWidgets('singular y plural de pistas en la frase', (tester) async {
      final _Repo repo = _Repo()
        ..a = _detail(1, tracks: 0)
        ..b = _detail(2, tracks: 1);
      await _open(tester, repo);
      await openSheet(tester);

      expect(find.textContaining('(no links, 1 track)'), findsOneWidget);
      expect(find.textContaining('(no links, 0 tracks)'), findsOneWidget);
    });

    testWidgets('Cancel cierra la hoja sin llamar', (tester) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await openSheet(tester);

      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();

      expect(find.text('Merge these artists?'), findsNothing);
      expect(find.text('Compare'), findsOneWidget);
      expect(repo.merges, isEmpty);
    });

    testWidgets('04d · «Merging…» en menos de 100 ms y el resto apagado', (
      tester,
    ) async {
      final _Repo repo = _Repo()..mergeGate = Completer<void>();
      await _open(tester, repo);
      await openSheet(tester);

      await tester.tap(sheetMerge());
      await tester.pump(const Duration(milliseconds: 50));

      expect(find.text('Merging…'), findsOneWidget);
      expect(find.text('Merge'), findsOneWidget); // solo el de debajo
      expect(
        tester.getSemantics(find.bySemanticsLabel('Merging…')),
        matchesSemantics(
          label: 'Merging…',
          isButton: true,
          isEnabled: false,
          hasEnabledState: true,
        ),
      );
      expect(
        tester.getSemantics(find.bySemanticsLabel('Cancel')),
        matchesSemantics(
          label: 'Cancel',
          isButton: true,
          isEnabled: false,
          hasEnabledState: true,
        ),
      );
      // Pulsar otra vez no lanza un segundo merge.
      await tester.tap(find.text('Merging…'), warnIfMissed: false);
      await tester.pump();
      expect(repo.merges, hasLength(1));

      repo.mergeGate!.complete();
      await tester.pumpAndSettle();
    });

    testWidgets('05a · sale bien: la fila sale de la lista y queda «Undo»', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      final ProviderContainer container = await _open(tester, repo);
      expect(container.read(adminDuplicateArtistsProvider).total, 1);

      await openSheet(tester);
      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(find.text('Compare'), findsNothing);
      expect(find.text('open'), findsOneWidget);
      final ArtistDuplicatesState list = container.read(
        adminDuplicateArtistsProvider,
      );
      expect(list.leaving, <String>{pairKey});
      expect(list.total, 0);
      final ToastState toast = container.read(toastControllerProvider);
      expect(toast.message, "Merged into «Guns N' Roses»");
      expect(toast.actions.map((ToastAction a) => a.label), <String>['Undo']);

      toast.actions.single.onPressed();
      await tester.pumpAndSettle();
      expect(repo.undoCalls, <String>['m1']);
    });

    testWidgets(
      'al deshacer con éxito se recarga la lista de ARTISTAS, no la de pistas',
      (tester) async {
        // Sin el `kind` en `undoMergeFromToast` se recargaba siempre la de
        // pistas: el aviso decía «Undone» y el par no volvía a la vista.
        final _Repo repo = _Repo()
          ..undoResult = MergeUndone(DateTime.utc(2026, 11, 19));
        final ProviderContainer container = await _open(tester, repo);

        await openSheet(tester);
        await tester.tap(sheetMerge());
        await tester.pumpAndSettle();
        final int fetchesAfterMerge = repo.pairFetches;

        container.read(toastControllerProvider).actions.single.onPressed();
        await tester.pumpAndSettle();

        expect(repo.pairFetches, greaterThan(fetchesAfterMerge));
      },
    );

    testWidgets(
      'Undo del aviso con merge.busy habla de ARTISTAS, no de pistas',
      (tester) async {
        final _Repo repo = _Repo()..undoResult = const MergeUndoBusy();
        final ProviderContainer container = await _open(tester, repo);
        await openSheet(tester);
        await tester.tap(sheetMerge());
        await tester.pumpAndSettle();

        container.read(toastControllerProvider).actions.single.onPressed();
        await tester.pumpAndSettle();

        final String? message = container.read(toastControllerProvider).message;
        expect(message, contains('artists'));
        expect(message, isNot(contains('tracks')));
      },
    );

    testWidgets(
      'Undo del aviso bloqueado por audio_changed no habla de audio',
      (tester) async {
        final _Repo repo = _Repo()
          ..undoResult = const MergeUndoBlocked(MergeUndoBlock.audioChanged);
        final ProviderContainer container = await _open(tester, repo);
        await openSheet(tester);
        await tester.tap(sheetMerge());
        await tester.pumpAndSettle();

        container.read(toastControllerProvider).actions.single.onPressed();
        await tester.pumpAndSettle();

        final String? message = container.read(toastControllerProvider).message;
        expect(message, "Couldn't undo: This merge can't be undone right now.");
        expect(message, isNot(contains('audio')));
      },
    );

    testWidgets('el motivo llega tal como se escribió, y vacío es nulo', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await openSheet(tester);

      await tester.enterText(find.byType(TextField), 'Same band, two imports');
      await tester.pump();
      expect(find.text('22 / 500'), findsOneWidget);
      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(repo.merges.single.reason, 'Same band, two imports');
      expect(repo.merges.single.absorbed, _id(2));
      expect(repo.merges.single.survivor, _id(1));
    });

    testWidgets('sin motivo se manda nulo', (tester) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await openSheet(tester);

      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(repo.merges.single.reason, isNull);
    });

    testWidgets('si el admin cambia el lado, la llamada va al revés', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await tester.tap(find.text('Keep this one').last);
      await tester.pump();
      await openSheet(tester);

      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(repo.merges.single.absorbed, _id(1));
      expect(repo.merges.single.survivor, _id(2));
    });

    testWidgets('un motivo de más de 500 caracteres no se envía', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await openSheet(tester);

      await tester.enterText(find.byType(TextField), 'x' * 501);
      await tester.pump();
      await tester.tap(sheetMerge(), warnIfMissed: false);
      await tester.pumpAndSettle();

      expect(repo.merges, isEmpty);
      expect(
        find.text("The reason can't be longer than 500 characters."),
        findsOneWidget,
      );
    });

    testWidgets('06c · mbid_conflict: aviso de 03d y «Merge» apagado', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.mbidConflict);
      final ProviderContainer container = await _open(tester, repo);
      await openSheet(tester);

      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(find.text('Merge these artists?'), findsNothing);
      expect(find.text('Compare'), findsOneWidget);
      expect(
        find.text(
          'These artists have different MusicBrainz IDs, so they are '
          'different artists.',
        ),
        findsOneWidget,
      );
      expect(
        tester.getSemantics(_merge()),
        matchesSemantics(
          label: 'Merge',
          isButton: true,
          isEnabled: false,
          hasEnabledState: true,
        ),
      );
      expect(container.read(adminDuplicateArtistsProvider).leaving, isEmpty);
      expect(repo.merges, hasLength(1));
    });

    for (final (String name, MergeFailure failure, String message)
        in <(String, MergeFailure, String)>[
          (
            '06b · busy',
            MergeFailure.busy,
            'Melora is busy with these artists. Try again in a moment.',
          ),
          (
            '06d · error de red o 5xx',
            MergeFailure.other,
            "Couldn't merge. Nothing was changed.",
          ),
        ]) {
      testWidgets('$name: aviso en la hoja y «Merge» vuelve para reintentar', (
        tester,
      ) async {
        final _Repo repo = _Repo()..mergeResult = MergeFailed(failure);
        final ProviderContainer container = await _open(tester, repo);
        await openSheet(tester);

        await tester.tap(sheetMerge());
        await tester.pumpAndSettle();

        expect(find.text('Merge these artists?'), findsOneWidget);
        expect(find.text(message), findsOneWidget);
        expect(find.text('Merging…'), findsNothing);
        expect(find.text('Merge'), findsNWidgets(2));
        expect(
          tester.getSemantics(find.bySemanticsLabel('Merge').last),
          matchesSemantics(
            label: 'Merge',
            isButton: true,
            isEnabled: true,
            hasEnabledState: true,
            hasTapAction: true,
          ),
        );
        // Nada cambió.
        final ArtistDuplicatesState list = container.read(
          adminDuplicateArtistsProvider,
        );
        expect(list.leaving, isEmpty);
        expect(list.total, 1);
        expect(container.read(toastControllerProvider).message, isNull);

        // Reintentar funciona.
        repo.mergeResult = const MergeDone(
          mergeId: 'm2',
          survivorId: '',
          audioOutcome: MergeAudioOutcome.none,
          downloadCancelled: false,
        );
        await tester.tap(sheetMerge());
        await tester.pumpAndSettle();
        expect(repo.merges, hasLength(2));
        expect(find.text('Compare'), findsNothing);
      });
    }

    testWidgets('06a · stale: vuelve a la lista recargada, con su aviso', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.stale);
      final ProviderContainer container = await _open(tester, repo);
      expect(repo.pairFetches, 1);
      expect(
        container.read(adminDuplicateArtistsProvider).hasStaleNotice,
        false,
      );

      await openSheet(tester);
      await tester.tap(sheetMerge());
      await tester.pumpAndSettle();

      expect(find.text('Compare'), findsNothing);
      expect(find.text('open'), findsOneWidget);
      expect(repo.pairFetches, 2);
      final ArtistDuplicatesState list = container.read(
        adminDuplicateArtistsProvider,
      );
      expect(list.hasStaleNotice, isTrue);
      expect(list.leaving, isEmpty);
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
