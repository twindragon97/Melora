// Respuesta de búsqueda y doble de `SearchController` compartidos por las
// pruebas de pantalla de búsqueda, móvil y escritorio (M7 C4, C5).

import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/state/search_controller.dart';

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

/// Fila de pista del catálogo en el formato del contrato, para las páginas
/// externas (M7 C10) que la mezclan con filas del proveedor.
Map<String, dynamic> localTrackRowFixture() => _localTrackRow();

SearchResponse searchResponseFixture({String externalStatus = 'ok'}) {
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
                'year': 1992,
              },
            ]
          : <dynamic>[],
    },
    'external': <String, dynamic>{'status': externalStatus},
  });
}

class StubSearchController extends SearchController {
  StubSearchController(this._initial);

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

SearchState loadedSearchState(SearchResponse response) => SearchState(
  query: 'acdc',
  type: SearchType.all,
  status: SearchStatus.loaded,
  response: response,
);
