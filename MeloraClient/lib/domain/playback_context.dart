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
  other;

  /// El nombre que viaja al servidor (`liked_songs`, no `likedSongs`).
  String get wireName => switch (this) {
    PlaybackContextKind.likedSongs => 'liked_songs',
    _ => name,
  };
}

class PlaybackContext {
  const PlaybackContext(this.kind, [this.id]);

  const PlaybackContext.album(String this.id)
    : kind = PlaybackContextKind.album;
  const PlaybackContext.artist(String this.id)
    : kind = PlaybackContextKind.artist;

  /// La búsqueda no tiene identificador: el texto buscado es dato del usuario
  /// y no se guarda como contexto.
  const PlaybackContext.search() : kind = PlaybackContextKind.search, id = null;

  /// [slug] es el de la página de género.
  const PlaybackContext.genre(String slug)
    : kind = PlaybackContextKind.genre,
      id = slug;

  /// [id] es el UUID de la playlist del usuario (M9, `m9-playlists.md` §2.3).
  const PlaybackContext.playlist(String this.id)
    : kind = PlaybackContextKind.playlist;

  /// Liked Songs no tiene id: hay una por usuario y el servidor la resuelve
  /// por el dueño de la escucha (M10, `m10-saves.md` §2.3).
  const PlaybackContext.likedSongs()
    : kind = PlaybackContextKind.likedSongs,
      id = null;

  /// Páginas externas, Catalogue, cola manual sin origen y todo lo que no
  /// pasa un contexto.
  static const PlaybackContext other = PlaybackContext(
    PlaybackContextKind.other,
  );

  final PlaybackContextKind kind;
  final String? id;

  @override
  bool operator ==(Object other) =>
      other is PlaybackContext && other.kind == kind && other.id == id;

  @override
  int get hashCode => Object.hash(kind, id);

  @override
  String toString() => 'PlaybackContext(${kind.name}, $id)';
}
