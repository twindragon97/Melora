// M24d C8-2: «Compare» de artistas en escritorio (D03c, D03d), la confirmación
// (D04b) y los errores (D06). Las vistas previas salen de `fromJson` sobre la
// forma que emite el servidor. La preselección la propone el servidor: las
// pruebas dan una respuesta donde el sugerido tiene MENOS pistas, que es lo que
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
import 'package:melora_client/features/admin/admin_merge_compare_artists_desktop.dart';
import 'package:melora_client/state/admin_duplicate_artists.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

/// Las pruebas leen el árbol de semántica: el asa se libera dentro del cuerpo,
/// porque la comprobación de fin de prueba corre antes que los `addTearDown`.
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
const String _blockedBanner =
    '⚠ These artists have different MusicBrainz IDs, so they are different '
    'artists';
const double _width = 1200;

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
  int previewCalls = 0;
  int pairFetches = 0;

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
  Future<ArtistMergePreviewResult> fetchArtistMergePreview({
    required String baseUrl,
    required String absorbedId,
    required String survivorId,
  }) async {
    previewCalls++;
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

  @override
  Future<MergeUndoResult> undoMerge({
    required String baseUrl,
    required String mergeId,
  }) async {
    undoCalls.add(mergeId);
    return MergeUndone(DateTime.utc(2026, 11, 19));
  }

  final List<String> dismissed = <String>[];

  @override
  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    dismissed.add('$aId:$bId');
    return DuplicateChangeResult.done;
  }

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

class _Opened {
  _Opened(this.container, this.closes);

  final ProviderContainer container;

  /// Cuántas veces el panel pidió cerrarse.
  final ValueNotifier<int> closes;
}

Future<_Opened> _open(WidgetTester tester, _Repo repo) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(_width, 900);
  addTearDown(tester.view.reset);
  final ValueNotifier<int> closes = ValueNotifier<int>(0);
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
        theme: MeloraTheme.desktop(),
        home: Scaffold(
          body: SingleChildScrollView(
            child: DesktopArtistComparePanel(
              pair: _pair(),
              onClose: () => closes.value++,
            ),
          ),
        ),
      ),
    ),
  );
  final ProviderContainer container = ProviderScope.containerOf(
    tester.element(find.byType(MaterialApp)),
  );
  container.listen(adminDuplicateArtistsProvider, (_, _) {});
  await tester.pumpAndSettle();
  return _Opened(container, closes);
}

/// Si la columna `column` (0 o 1) lleva «✓ Keeps».
bool _keeps(WidgetTester tester, int column) {
  final Finder keeps = find.text('✓ Keeps');
  expect(keeps, findsOneWidget);
  final double keepsX = tester.getCenter(keeps).dx;
  return column == 0 ? keepsX < _width / 2 : keepsX > _width / 2;
}

Finder _mergeButton() => find.bySemanticsLabel('Merge');

Future<void> _openDialog(WidgetTester tester) async {
  await tester.tap(find.text('Merge'));
  await tester.pumpAndSettle();
}

Finder _dialogMerge() => find.text('Merge').last;

void _expectMergeOff(WidgetTester tester) {
  expect(
    tester.getSemantics(_mergeButton()),
    matchesSemantics(
      label: 'Merge',
      isButton: true,
      isEnabled: false,
      hasEnabledState: true,
    ),
  );
}

void main() {
  group('D03c · comparar artistas', () {
    testWidgets('los dos lados, con los rótulos de la maqueta de escritorio', (
      tester,
    ) async {
      await _open(tester, _Repo());

      expect(find.text("Guns N' Roses"), findsNWidgets(2));
      expect(find.text('MUSICBRAINZ ID'), findsNWidgets(2));
      expect(find.text('YOUTUBE MUSIC'), findsNWidgets(2));
      expect(find.text('IN THE CATALOGUE'), findsNWidgets(2));
      expect(find.text('ADDED'), findsNWidgets(2));
      expect(find.text(_mbid), findsOneWidget);
      expect(find.text(_youtube), findsOneWidget);
      expect(find.text('3 tracks · 1 album'), findsOneWidget);
      expect(find.text('1 track · 0 albums'), findsOneWidget);
      expect(find.text('Added 12 Mar 2026'), findsOneWidget);
      expect(find.text('Added 2 Nov 2026'), findsOneWidget);
      expect(find.text('✓ Keeps'), findsOneWidget);
      expect(find.text('Will be merged'), findsOneWidget);
      expect(find.text('Keep this one'), findsNWidgets(2));
      expect(find.text('Not a duplicate'), findsOneWidget);
      expect(find.textContaining('different MusicBrainz IDs'), findsNothing);
      expect(
        tester.getSemantics(_mergeButton()),
        matchesSemantics(
          label: 'Merge',
          isButton: true,
          isEnabled: true,
          hasEnabledState: true,
          hasTapAction: true,
        ),
      );
    });

    testWidgets('sin vínculo: los textos de ausencia', (tester) async {
      await _open(tester, _Repo());

      expect(find.text('No YouTube Music link'), findsOneWidget);
      expect(find.text('No MusicBrainz ID'), findsOneWidget);
    });

    testWidgets('la preselección sigue al servidor aunque tenga menos pistas', (
      tester,
    ) async {
      // El lado B tiene 1 pista y ningún vínculo, pero el servidor lo propone.
      await _open(tester, _Repo()..suggested = 2);

      expect(_keeps(tester, 1), isTrue);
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

    testWidgets('«Not a duplicate» descarta el par y cierra el panel', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      final _Opened opened = await _open(tester, repo);

      await tester.tap(find.text('Not a duplicate'));
      await tester.pumpAndSettle();

      expect(opened.closes.value, 1);
      expect(repo.dismissed, <String>['${_id(1)}:${_id(2)}']);
    });
  });

  group('D03d · bloqueado', () {
    testWidgets('aviso y «Merge» presente pero apagado, columnas sin elegir', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..blocked = true
        ..a = _detail(1, youtube: _youtube, mbid: _mbid, tracks: 14, albums: 2)
        ..b = _detail(2, mbid: _otherMbid);
      await _open(tester, repo);

      expect(find.text(_blockedBanner), findsOneWidget);
      expect(find.text('Merge'), findsOneWidget);
      _expectMergeOff(tester);
      expect(find.text('Not a duplicate'), findsOneWidget);
      // La maqueta no pinta insignia, «Keep this one» ni «Added».
      expect(find.text('✓ Keeps'), findsNothing);
      expect(find.text('Will be merged'), findsNothing);
      expect(find.text('Keep this one'), findsNothing);
      expect(find.text('ADDED'), findsNothing);
      expect(find.text('14 tracks · 2 albums'), findsOneWidget);
      expect(find.text(_otherMbid), findsOneWidget);
    });
  });

  group('D04b · confirmar y fusionar', () {
    const String pairKey =
        '00000000-0000-0000-0000-000000000001:'
        '00000000-0000-0000-0000-000000000002';

    testWidgets('el diálogo dice lo que pasa, con el orden de la maqueta', (
      tester,
    ) async {
      await _open(tester, _Repo());
      await _openDialog(tester);

      expect(find.text('Merge these artists?'), findsOneWidget);
      expect(
        find.text(
          "«Guns N' Roses» (1 track, no links) will be merged into "
          "«Guns N' Roses» (3 tracks, MusicBrainz and YouTube Music links). "
          'Likes, follows and other listener data move to the one that '
          "stays. Nobody's data is shown to you.",
        ),
        findsOneWidget,
      );
      expect(
        find.text(
          'You can undo this from Merge history. Changes listeners make after '
          'the merge are kept.',
        ),
        findsOneWidget,
      );
      expect(find.text('Reason (optional)'), findsOneWidget);
      expect(find.text('Why are you merging these two?'), findsOneWidget);
    });

    testWidgets('«Merging…» en menos de 100 ms y el resto apagado', (
      tester,
    ) async {
      final _Repo repo = _Repo()..mergeGate = Completer<void>();
      await _open(tester, repo);
      await _openDialog(tester);

      await tester.tap(_dialogMerge());
      await tester.pump(const Duration(milliseconds: 50));

      expect(find.text('Merging…'), findsOneWidget);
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

    testWidgets('D05a · sale bien: la fila sale de la lista y queda «Undo»', (
      tester,
    ) async {
      final _Repo repo = _Repo();
      final _Opened opened = await _open(tester, repo);
      expect(opened.container.read(adminDuplicateArtistsProvider).total, 1);

      await _openDialog(tester);
      await tester.tap(_dialogMerge());
      await tester.pumpAndSettle();

      expect(find.text('Merge these artists?'), findsNothing);
      expect(opened.closes.value, 1);
      final ArtistDuplicatesState list = opened.container.read(
        adminDuplicateArtistsProvider,
      );
      expect(list.leaving, <String>{pairKey});
      expect(list.total, 0);
      final ToastState toast = opened.container.read(toastControllerProvider);
      expect(toast.message, "Merged into «Guns N' Roses»");
      expect(toast.actions.map((ToastAction a) => a.label), <String>['Undo']);

      // Deshacer recarga la lista de ARTISTAS, no la de pistas.
      final int fetchesAfterMerge = repo.pairFetches;
      toast.actions.single.onPressed();
      await tester.pumpAndSettle();
      expect(repo.undoCalls, <String>['m1']);
      expect(repo.pairFetches, greaterThan(fetchesAfterMerge));
    });

    testWidgets(
      'el motivo llega tal cual, y la llamada sigue al lado elegido',
      (tester) async {
        final _Repo repo = _Repo();
        await _open(tester, repo);
        await tester.tap(find.text('Keep this one').last);
        await tester.pump();
        await _openDialog(tester);

        await tester.enterText(
          find.byType(TextField),
          'Same band, two imports',
        );
        await tester.pump();
        await tester.tap(_dialogMerge());
        await tester.pumpAndSettle();

        expect(repo.merges.single.reason, 'Same band, two imports');
        expect(repo.merges.single.absorbed, _id(1));
        expect(repo.merges.single.survivor, _id(2));
      },
    );

    testWidgets('sin motivo se manda nulo', (tester) async {
      final _Repo repo = _Repo();
      await _open(tester, repo);
      await _openDialog(tester);

      await tester.tap(_dialogMerge());
      await tester.pumpAndSettle();

      expect(repo.merges.single.reason, isNull);
    });

    testWidgets('Cancel cierra el diálogo sin llamar', (tester) async {
      final _Repo repo = _Repo();
      final _Opened opened = await _open(tester, repo);
      await _openDialog(tester);

      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();

      expect(find.text('Merge these artists?'), findsNothing);
      expect(repo.merges, isEmpty);
      expect(opened.closes.value, 0);
    });
  });

  group('D06 · errores', () {
    testWidgets('D06c · mbid_conflict: el panel pasa a bloqueado', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.mbidConflict);
      final _Opened opened = await _open(tester, repo);
      await _openDialog(tester);

      await tester.tap(_dialogMerge());
      await tester.pumpAndSettle();

      expect(find.text('Merge these artists?'), findsNothing);
      expect(find.text(_blockedBanner), findsOneWidget);
      expect(find.text('Merge'), findsOneWidget);
      _expectMergeOff(tester);
      expect(find.text('Keep this one'), findsNothing);
      expect(opened.closes.value, 0);
      expect(
        opened.container.read(adminDuplicateArtistsProvider).leaving,
        isEmpty,
      );
    });

    for (final (String name, MergeFailure failure, String message)
        in <(String, MergeFailure, String)>[
          (
            'D06b · busy',
            MergeFailure.busy,
            '⚠ Melora is busy with these artists. Try again in a moment.',
          ),
          (
            'D06d · red o 5xx',
            MergeFailure.other,
            "⚠ Couldn't merge. Nothing was changed.",
          ),
        ]) {
      testWidgets('$name: aviso en el diálogo y nada cambia', (tester) async {
        final _Repo repo = _Repo()..mergeResult = MergeFailed(failure);
        final _Opened opened = await _open(tester, repo);
        await _openDialog(tester);

        await tester.tap(_dialogMerge());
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
        final ArtistDuplicatesState list = opened.container.read(
          adminDuplicateArtistsProvider,
        );
        expect(list.leaving, isEmpty);
        expect(list.total, 1);
        expect(opened.closes.value, 0);
        expect(opened.container.read(toastControllerProvider).message, isNull);
      });
    }

    testWidgets('D06a · stale: «Refresh the list» recarga y cierra el panel', (
      tester,
    ) async {
      final _Repo repo = _Repo()
        ..mergeResult = const MergeFailed(MergeFailure.stale);
      final _Opened opened = await _open(tester, repo);
      final int fetchesBefore = repo.pairFetches;
      await _openDialog(tester);

      await tester.tap(_dialogMerge());
      await tester.pumpAndSettle();

      // Primero el diálogo cambia; aún no se ha recargado nada.
      expect(find.text("Couldn't merge"), findsOneWidget);
      expect(
        find.text('⚠ This pair changed while you were looking. Refresh.'),
        findsOneWidget,
      );
      expect(repo.pairFetches, fetchesBefore);

      await tester.tap(find.text('Refresh the list'));
      await tester.pumpAndSettle();

      expect(repo.pairFetches, fetchesBefore + 1);
      expect(opened.closes.value, 1);
      final ArtistDuplicatesState list = opened.container.read(
        adminDuplicateArtistsProvider,
      );
      expect(list.hasStaleNotice, isTrue);
      expect(list.leaving, isEmpty);
    });
  });
}
