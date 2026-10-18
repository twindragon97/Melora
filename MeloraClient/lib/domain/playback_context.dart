/// De dónde se pidió una reproducción (M8 C1, `m8-library.md` §2.3.1).
///
/// Es la versión **tipada** del "Playing from" de la interfaz: el texto
/// (`playingFromLabel`) sirve para pintar, esto sirve para decirle al servidor
/// de dónde vino una escucha. Nunca lleva datos del usuario, solo el tipo de
/// origen y, si lo hay, su identificador público.
library;

enum PlaybackContextKind {
  album,
  artist,
  search,
  genre,
  playlist,
  likedSongs,
  externalAlbum,
  other;

  /// El nombre que viaja al servidor (`liked_songs`, no `likedSongs`).
  String get wireName => switch (this) {
    PlaybackContextKind.likedSongs => 'liked_songs',
    PlaybackContextKind.externalAlbum => 'external_album',
    _ => name,
  };
}

class PlaybackContext {
  const PlaybackContext(this.kind, [this.id]) : title = null;

  const PlaybackContext.album(String this.id)
    : kind = PlaybackContextKind.album,
      title = null;
  const PlaybackContext.artist(String this.id)
    : kind = PlaybackContextKind.artist,
      title = null;

  /// La búsqueda no tiene identificador: el texto buscado es dato del usuario
  /// y no se guarda como contexto.
  const PlaybackContext.search()
    : kind = PlaybackContextKind.search,
      id = null,
      title = null;

  /// [slug] es el de la página de género.
  const PlaybackContext.genre(String slug)
    : kind = PlaybackContextKind.genre,
      id = slug,
      title = null;

  /// [id] es el UUID de la playlist del usuario (M9, `m9-playlists.md` §2.3).
  const PlaybackContext.playlist(String this.id)
    : kind = PlaybackContextKind.playlist,
      title = null;

  /// Liked Songs no tiene id: hay una por usuario y el servidor la resuelve
  /// por el dueño de la escucha (M10, `m10-saves.md` §2.3).
  const PlaybackContext.likedSongs()
    : kind = PlaybackContextKind.likedSongs,
      id = null,
      title = null;

  /// Página de álbum de YouTube Music (M10 v2 C7, D-215): [browseId] es el
  /// `MPREb_…` y [title] el título que el servidor guarda para pintar la tarjeta
  /// de Recently played (no hay fila de catálogo de donde sacarlo).
  const PlaybackContext.externalAlbum({
    required String browseId,
    required String this.title,
  }) : kind = PlaybackContextKind.externalAlbum,
       id = browseId;

  /// Páginas externas, Catalogue, cola manual sin origen y todo lo que no
  /// pasa un contexto.
  static const PlaybackContext other = PlaybackContext(
    PlaybackContextKind.other,
  );

  final PlaybackContextKind kind;
  final String? id;

  /// Solo `externalAlbum`.
  final String? title;

  @override
  bool operator ==(Object other) =>
      other is PlaybackContext &&
      other.kind == kind &&
      other.id == id &&
      other.title == title;

  @override
  int get hashCode => Object.hash(kind, id, title);

  @override
  String toString() =>
      'PlaybackContext(${kind.name}, $id${title == null ? '' : ', $title'})';
}
