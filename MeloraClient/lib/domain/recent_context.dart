/// Un contexto de «Recently played» (M8 C10, `m8-library.md` §2.4.2): un
/// álbum o un artista escuchado hace poco. Son contextos y no pistas; el
/// historial por pista es [HistoryEntry].
library;

enum RecentContextKind { album, artist, playlist }

class RecentContext {
  const RecentContext({
    required this.kind,
    required this.id,
    required this.title,
    required this.lastPlayedAt,
    this.artistName,
  });

  final RecentContextKind kind;
  final String id;

  /// Título del álbum o nombre del artista.
  final String title;

  /// Sólo los álbumes: nombre de su artista, que es el subtítulo de la tarjeta.
  final String? artistName;
  final DateTime lastPlayedAt;
}
