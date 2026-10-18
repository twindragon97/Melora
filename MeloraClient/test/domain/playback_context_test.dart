import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/playback_context.dart';

void main() {
  test('toString incluye el título del álbum externo', () {
    const PlaybackContext context = PlaybackContext.externalAlbum(
      browseId: 'MPREb_abc',
      title: 'Live Album',
    );

    expect(context.toString(), contains('Live Album'));
  });
}
