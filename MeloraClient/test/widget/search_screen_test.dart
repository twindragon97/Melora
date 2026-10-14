// Búsqueda móvil (M7 C4): pinta desde `SearchController`, sin resultado
// destacado, con las dos secciones por tipo y el aviso de externa no
// disponible. El controlador es un doble que anota lo que la pantalla le pide.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/ui/filter_chips.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, dynamic> _localTrackRow() => <String, dynamic>{
  'item_id': 'i-1',
  'position': 1,
  'track': <String, dynamic>{
    'id': 't-1',
    'title': 'Thunderstruck',
    'artists': <dynamic>[
      <String, dynamic>{
        'artist_id': 'a-1',
        'name': 'AC/DC',
        'role': 'primary',
        'position': 0,
      },
    ],
    'album': <String, dynamic>{
      'album_id': 'al-1',
      'title': 'The Razors Edge',
      'artwork': null,
    },
    'duration_ms': 292000,
    'isrc': null,
    'variant': <String, dynamic>{
      'version_type': 'original',
      'explicitness': 'clean',
      'version_label': null,
      'remaster_year': null,
      'is_official_audio': true,
    },
    'variant_key': 'vk-1',
    'availability': 'available',
    'artwork': null,
  },
  'user_state': <String, dynamic>{'is_liked': false, 'in_library': false},
  'availability': 'available',
  'playback_state': 'idle',
  'available_actions': <dynamic>['play'],
};

SearchResponse _response({String externalStatus = 'ok'}) {
  final bool externalOk = externalStatus == 'ok';
  return SearchResponse.fromJson(<String, dynamic>{
    'query': 'acdc',
    'type': 'all',
    // El contrato lo trae; el prototipo no lo tiene y la pantalla lo ignora.
    'top_result': <String, dynamic>{
      'kind': 'track',
      'item': <String, dynamic>{
        'video_id': 'vid-top',
        'title': 'Destacado Fantasma',
        'artists': <dynamic>['AC/DC'],
        'album_title': null,
        'duration_ms': null,
        'explicit': false,
      },
    },
    'tracks': <String, dynamic>{
      'on_your_server': <dynamic>[_localTrackRow()],
      'not_on_your_server_yet': externalOk
          ? <dynamic>[
              <String, dynamic>{
                'video_id': 'vid-1',
                'title': 'Thunderstruck (Live) <b>x</b>',
                'artists': <dynamic>['AC/DC'],
                'album_title': 'Live',
                'duration_ms': 300000,
                'explicit': false,
              },
            ]
          : <dynamic>[],
    },
    'artists': <String, dynamic>{
      'on_your_server': <dynamic>[
        <String, dynamic>{'id': 'a-1', 'name': 'AC/DC'},
      ],
      'not_on_your_server_yet': externalOk
          ? <dynamic>[
              <String, dynamic>{'browse_id': 'UC1', 'name': 'AC/DC'},
            ]
          : <dynamic>[],
    },
    'albums': <String, dynamic>{
      'on_your_server': <dynamic>[
        <String, dynamic>{
          'id': 'al-1',
          'title': 'The Razors Edge',
          'release_date': '1990-09-24',
          'release_type': 'album',
          'edition': 'standard',
          'total_tracks': 10,
          'artwork': null,
        },
      ],
      'not_on_your_server_yet': externalOk
          ? <dynamic>[
              <String, dynamic>{
                'browse_id': 'MP1',
                'title': 'Live Album',
                'artists': <dynamic>['AC/DC'],
                'year': '1992',
              },
            ]
          : <dynamic>[],
    },
    'external': <String, dynamic>{'status': externalStatus},
  });
}

class _StubSearchController extends SearchController {
  _StubSearchController(this._initial);

  final SearchState _initial;
  final List<String> queries = <String>[];
  final List<SearchType> types = <SearchType>[];

  @override
  SearchState build() => _initial;

  @override
  void setQuery(String rawQuery) {
    queries.add(rawQuery);
    state = state.copyWith(query: rawQuery.trim());
  }

  @override
  void setType(SearchType type) {
    types.add(type);
    state = state.copyWith(type: type);
  }
}

SearchState _loaded(SearchResponse response) => SearchState(
  query: 'acdc',
  type: SearchType.all,
  status: SearchStatus.loaded,
  response: response,
);

Future<_StubSearchController> _pump(
  WidgetTester tester,
  SearchState initial,
) async {
  tester.view.physicalSize = const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _StubSearchController stub = _StubSearchController(initial);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [searchControllerProvider.overrideWith(() => stub)],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const SearchScreen(),
      ),
    ),
  );
  if (initial.query.isNotEmpty) {
    // La pantalla decide reposo o resultados por el texto del campo.
    await tester.enterText(find.byType(TextField), initial.query);
    stub.queries.clear();
  }
  await tester.pump();
  return stub;
}

void main() {
  testWidgets('All: secciones por tipo, cada una con local y externa', (
    tester,
  ) async {
    await _pump(tester, _loaded(_response()));
    // Cada nombre sale dos veces: el chip y el título de la sección.

    expect(find.text('Songs'), findsNWidgets(2));
    expect(find.text('Artists'), findsNWidgets(2));
    expect(find.text('Albums'), findsNWidgets(2));
    expect(find.text('ON YOUR SERVER'), findsNWidgets(3));
    expect(find.text('NOT ON YOUR SERVER YET'), findsNWidgets(3));
    expect(find.text('Thunderstruck'), findsOneWidget);
    // Texto del proveedor tal cual, sin interpretar el marcado.
    expect(find.text('Thunderstruck (Live) <b>x</b>'), findsOneWidget);
    // D-157: el mismo artista sale en las dos secciones, sin deduplicar.
    expect(find.text('AC/DC'), findsNWidgets(2));
    expect(find.text('Live Album'), findsOneWidget);
  });

  testWidgets('no pinta resultado destacado (D-159)', (tester) async {
    await _pump(tester, _loaded(_response()));

    expect(find.text('Destacado Fantasma'), findsNothing);
  });

  testWidgets('un chip acota y se lo dice al controlador', (tester) async {
    final _StubSearchController stub = await _pump(
      tester,
      _loaded(_response()),
    );

    await tester.tap(
      find.descendant(
        of: find.byType(FilterChips),
        matching: find.text(AppStrings.searchFilterSongs),
      ),
    );
    await tester.pump();

    expect(stub.types, <SearchType>[SearchType.songs]);
    expect(find.text('Songs'), findsNWidgets(2));
    expect(find.text('Artists'), findsOneWidget); // solo el chip
    expect(find.text('Albums'), findsOneWidget);
  });

  testWidgets('teclear llama a setQuery', (tester) async {
    final _StubSearchController stub = await _pump(
      tester,
      const SearchState.initial(),
    );

    await tester.enterText(find.byType(TextField), 'acdc');
    await tester.pump();

    expect(stub.queries, <String>['acdc']);
  });

  testWidgets('externa no disponible: pinta lo local y avisa', (tester) async {
    await _pump(tester, _loaded(_response(externalStatus: 'unavailable')));

    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text('The Razors Edge'), findsOneWidget);
    expect(find.text(AppStrings.searchExternalUnavailable), findsOneWidget);
    expect(find.text('Thunderstruck (Live) <b>x</b>'), findsNothing);
    expect(find.text('Live Album'), findsNothing);
  });

  testWidgets('cargando sin respuesta previa: estado de carga', (tester) async {
    await _pump(
      tester,
      const SearchState(
        query: 'acdc',
        type: SearchType.all,
        status: SearchStatus.loading,
      ),
    );

    expect(find.byType(LoadingState), findsOneWidget);
  });
}
