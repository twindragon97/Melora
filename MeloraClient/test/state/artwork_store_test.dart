import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_store.dart';

ServerArtwork art(
  String id,
  ServerArtworkState state, {
  String? blurhash,
  String? url,
  DateTime? expiresAt,
}) => ServerArtwork(
  artworkId: id,
  state: state,
  blurhash: blurhash,
  urlTemplate: url,
  expiresAt: expiresAt,
);

void main() {
  late ProviderContainer container;
  late ArtworkStore store;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
    store = container.read(artworkStoreProvider.notifier);
  });

  ServerArtwork? get(String id) => container.read(artworkStoreProvider)[id];

  test('un id desconocido no existe y touch no lo crea', () {
    expect(get('x'), isNull);
    expect(store.lookup('x'), isNull);
    store.touch('x');
    expect(store.pendingIds(10), isEmpty);
    expect(container.read(artworkStoreProvider), isEmpty);
  });

  test('la primera vez se guarda tal cual', () {
    final a = art('a', ServerArtworkState.pending, blurhash: 'h');
    store.merge(a);
    expect(get('a'), a);
  });

  test('available no retrocede a pending y conserva url', () {
    store.merge(art('a', ServerArtworkState.available, url: 'u/{profile}'));
    store.merge(art('a', ServerArtworkState.pending));
    expect(get('a')!.state, ServerArtworkState.available);
    expect(get('a')!.urlTemplate, 'u/{profile}');
  });

  test('unavailable no retrocede a pending', () {
    store.merge(art('a', ServerArtworkState.unavailable));
    store.merge(art('a', ServerArtworkState.pending));
    expect(get('a')!.state, ServerArtworkState.unavailable);
  });

  test('pending avanza a available y a unavailable', () {
    store.merge(art('a', ServerArtworkState.pending));
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    expect(get('a')!.state, ServerArtworkState.available);
    store.merge(art('b', ServerArtworkState.pending));
    store.merge(art('b', ServerArtworkState.unavailable));
    expect(get('b')!.state, ServerArtworkState.unavailable);
  });

  test('un definitivo pisa a otro definitivo y unavailable borra la url', () {
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    store.merge(art('a', ServerArtworkState.unavailable));
    expect(get('a')!.state, ServerArtworkState.unavailable);
    expect(get('a')!.urlTemplate, isNull);
  });

  test('el blurhash no se pierde con null y se puede cambiar', () {
    store.merge(art('a', ServerArtworkState.pending, blurhash: 'h1'));
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    expect(get('a')!.blurhash, 'h1');
    store.merge(art('a', ServerArtworkState.available, blurhash: 'h2'));
    expect(get('a')!.blurhash, 'h2');
  });

  test('la url se renueva con una que no caduca antes', () {
    final t0 = DateTime.utc(2026, 1, 1, 10);
    store.merge(
      art('a', ServerArtworkState.available, url: 'old', expiresAt: t0),
    );
    store.merge(
      art(
        'a',
        ServerArtworkState.available,
        url: 'new',
        expiresAt: t0.add(const Duration(hours: 1)),
      ),
    );
    expect(get('a')!.urlTemplate, 'new');
    expect(get('a')!.expiresAt, t0.add(const Duration(hours: 1)));
  });

  test('una url que caduca antes (respuesta vieja) no pisa la guardada', () {
    final t0 = DateTime.utc(2026, 1, 1, 10);
    store.merge(
      art('a', ServerArtworkState.available, url: 'new', expiresAt: t0),
    );
    store.merge(
      art(
        'a',
        ServerArtworkState.available,
        url: 'stale',
        expiresAt: t0.subtract(const Duration(hours: 1)),
      ),
    );
    expect(get('a')!.urlTemplate, 'new');
    expect(get('a')!.expiresAt, t0);
  });

  test('una respuesta sin url no borra la guardada', () {
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    store.merge(art('a', ServerArtworkState.available));
    expect(get('a')!.urlTemplate, 'u');
  });

  test('fusionar lo mismo no notifica', () {
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    int notifications = 0;
    container.listen(artworkStoreProvider, (_, _) => notifications++);
    store.merge(art('a', ServerArtworkState.pending));
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    expect(notifications, 0);
  });

  test('pendingIds sigue los cambios de estado', () {
    store.mergeAll([
      art('a', ServerArtworkState.pending),
      art('b', ServerArtworkState.pending),
      art('c', ServerArtworkState.available, url: 'u'),
    ]);
    expect(store.pendingIds(10), unorderedEquals(['a', 'b']));
    store.merge(art('a', ServerArtworkState.available, url: 'u'));
    expect(store.pendingIds(10), ['b']);
    store.merge(art('b', ServerArtworkState.unavailable));
    expect(store.pendingIds(10), isEmpty);
    store.merge(art('b', ServerArtworkState.pending));
    expect(store.pendingIds(10), isEmpty);
  });

  test('pendingIds va por uso reciente y respeta el limite', () {
    store.mergeAll([
      art('a', ServerArtworkState.pending),
      art('b', ServerArtworkState.pending),
      art('c', ServerArtworkState.pending),
    ]);
    expect(store.pendingIds(10), ['c', 'b', 'a']);
    store.touch('a');
    expect(store.pendingIds(10), ['a', 'c', 'b']);
    expect(store.pendingIds(2), ['a', 'c']);
    expect(store.pendingIds(0), isEmpty);
  });
}
