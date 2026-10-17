/// Destino de una tarjeta de «Recently played». Lo comparten las dos shells
/// para que un tipo nuevo de contexto no pueda caer en la rama de álbum de una
/// de ellas (`playlist` ya lo hizo, M9 C9).
library;

import '../../app/routing/routes.dart';
import '../../domain/recent_context.dart';

String recentContextRoute(RecentContext context) => switch (context.kind) {
  RecentContextKind.album => Routes.catalogAlbum(context.id),
  RecentContextKind.artist => Routes.catalogArtist(context.id),
  RecentContextKind.playlist => Routes.playlist(context.id),
  // Provisional hasta C15 (M10): el índice de Liked existente, no la Liked real.
  RecentContextKind.likedSongs => Routes.libraryLiked,
};
