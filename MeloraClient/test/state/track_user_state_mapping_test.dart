// M8 C9a: `user_state.is_liked` de la fila llega a `TrackListItem.userState`
// y no al objeto de catálogo `Track` (`m6-catalog.md` §6.5).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/server_catalog_controller.dart';

import '../support/search_screen_fixtures.dart';

TrackListItem _itemWith({required bool isLiked}) {
  final Map<String, dynamic> json = localTrackRowFixture();
  (json['user_state'] as Map<String, dynamic>)['is_liked'] = isLiked;
  return trackListItemFromResponse(TrackListItemResponse.fromJson(json));
}

void main() {
  test('is_liked true se mapea a userState.isLiked', () {
    expect(_itemWith(isLiked: true).userState.isLiked, isTrue);
  });

  test('is_liked false se mapea a userState.isLiked false', () {
    expect(_itemWith(isLiked: false).userState.isLiked, isFalse);
  });
}
