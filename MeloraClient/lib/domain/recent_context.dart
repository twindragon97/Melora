/// Un contexto de «Recently played» (M8 C10, `m8-library.md` §2.4.2): un
/// álbum o un artista escuchado hace poco. Son contextos y no pistas; el
/// historial por pista es [HistoryEntry].
library;

enum RecentContextKind { album, artist, playlist, likedSongs, externalAlbum }

class RecentContext {
  const RecentContext({
    required this.kind,
    required this.id,
    required this.title,
    required this.lastPlayedAt,
    this.artistName,
  });

  /// La tarjeta de Liked Songs (M10 D-196): no tiene id ni título propios,
  /// la interfaz pone el texto. `id` queda vacío.
  const RecentContext.likedSongs({required this.lastPlayedAt})
    : kind = RecentContextKind.likedSongs,
      id = '',
      title = '',
      artistName = null;

  /// Álbum de YouTube Music (M10 v2 C7, D-215): [id] es el `browse_id`.
  const RecentContext.externalAlbum({
    required this.id,
    required this.title,
    required this.lastPlayedAt,
  }) : kind = RecentContextKind.externalAlbum,
       artistName = null;

  final RecentContextKind kind;
  final String id;

  /// Título del álbum o nombre del artista.
  final String title;

  /// Sólo los álbumes: nombre de su artista, que es el subtítulo de la tarjeta.
  final String? artistName;
  final DateTime lastPlayedAt;
}
