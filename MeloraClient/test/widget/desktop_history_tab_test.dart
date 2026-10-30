// M8 C7: pestaña History de escritorio sobre el controlador real (C5): grupos con
// cabecera, vacío, cargando, error con reintento, cargar más y contexto
// `other` al tocar una fila.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/domain/history_entry.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/state/history_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/search_screen_fixtures.dart';

HistoryEntry _entry(String listenId, DateTime playedAt) {
  final Map<String, dynamic> json = localTrackRowFixture();
  json['item_id'] = listenId;
  return HistoryEntry(
    listenId: listenId,
    playedAt: playedAt.toUtc(),
    item: trackListItemFromResponse(TrackListItemResponse.fromJson(json)),
  );
}

class _FakeHistoryController extends HistoryController {
  _FakeHistoryController(this.initial);

  final HistoryState initial;
  int reloads = 0;
  int loadMores = 0;

  @override
  HistoryState build() => initial;

  @override
  Future<void> reload() async => reloads++;

  @override
  Future<void> loadMore() async => loadMores++;
}

Future<_FakeHistoryController> _pump(
  WidgetTester tester,
  HistoryState state,
) async {
  tester.view.physicalSize = const Size(1440, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _FakeHistoryController fake = _FakeHistoryController(state);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        historyControllerProvider.overrideWith(() => fake),
      ],
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: const DesktopLibraryScreen(tab: DesktopLibraryTab.history),
      ),
    ),
  );
  await tester.pump();
  return fake;
}

void main() {
  _openReloadsTest();

  testWidgets('agrupa en Today, Yesterday y un grupo con fecha', (
    WidgetTester tester,
  ) async {
    final DateTime now = DateTime.now();
    await _pump(
      tester,
      HistoryState(
        hasLoaded: true,
        entries: <HistoryEntry>[
          _entry('l-1', now),
          // Días naturales a mediodía: restar horas cambia de fecha si hay un
          // cambio de hora de por medio.
          _entry('l-2', DateTime(now.year, now.month, now.day - 1, 12)),
          _entry('l-3', DateTime(now.year, now.month, now.day - 20, 12)),
        ],
      ),
    );

    final DateTime old = DateTime(now.year, now.month, now.day - 20);
    final DateTime oldDay = DateTime.utc(old.year, old.month, old.day);
    expect(find.text('TODAY'), findsOneWidget);
    expect(find.text('YESTERDAY'), findsOneWidget);
    expect(
      find.text(AppStrings.historyDateLabel(oldDay).toUpperCase()),
      findsOneWidget,
    );
  });

  testWidgets('sin escuchas muestra el vacío del diseño', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const HistoryState(hasLoaded: true));

    expect(find.text(AppStrings.historyEmpty), findsOneWidget);
    expect(find.byType(LoadingState), findsNothing);
  });

  testWidgets('antes de la primera respuesta muestra el esqueleto', (
    WidgetTester tester,
  ) async {
    await _pump(tester, const HistoryState(isLoading: true));

    expect(find.byType(LoadingState), findsOneWidget);
    expect(find.text(AppStrings.historyEmpty), findsNothing);
  });

  testWidgets('el error ofrece reintentar y llama a reload', (
    WidgetTester tester,
  ) async {
    final _FakeHistoryController fake = await _pump(
      tester,
      const HistoryState(error: CatalogErrorCode.unavailable),
    );

    expect(find.byType(ErrorState), findsOneWidget);
    await tester.tap(find.text(AppStrings.retry));
    await tester.pump();

    // Una al abrir la pantalla y otra por el reintento.
    expect(fake.reloads, 2);
  });

  testWidgets('con más páginas, Load more llama a loadMore', (
    WidgetTester tester,
  ) async {
    final _FakeHistoryController fake = await _pump(
      tester,
      HistoryState(
        hasLoaded: true,
        nextCursor: 'c1',
        entries: <HistoryEntry>[_entry('l-1', DateTime.now())],
      ),
    );

    await tester.tap(find.text(AppStrings.historyLoadMore));
    await tester.pump();

    expect(fake.loadMores, 1);
  });

  testWidgets('tocar una fila reproduce con el contexto other', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      HistoryState(
        hasLoaded: true,
        entries: <HistoryEntry>[_entry('l-1', DateTime.now())],
      ),
    );

    await tester.tap(find.text('Thunderstruck'));
    await tester.pump();

    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(DesktopLibraryScreen)),
    );
    final PlaybackSessionState playback = container.read(
      playbackControllerProvider,
    );
    expect(playback.currentTrackId, isNotNull);
    expect(playback.playbackContext, PlaybackContext.other);
  });
}

// El historial es del servidor y lo comparten los dispositivos: abrirlo lo
// recarga, y lo que ya se veía no se esconde tras un esqueleto.
void _openReloadsTest() {
  testWidgets('abrir History recarga sin vaciar lo cargado', (
    WidgetTester tester,
  ) async {
    final _FakeHistoryController fake = await _pump(
      tester,
      HistoryState(
        hasLoaded: true,
        entries: <HistoryEntry>[_entry('l-1', DateTime.now())],
      ),
    );

    expect(fake.reloads, 1);
    expect(find.byType(LoadingState), findsNothing);
    expect(find.text('Thunderstruck'), findsOneWidget);
  });
}
