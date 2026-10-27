/// Destino de una tarjeta de «Recently played». Lo comparten las dos shells
/// para que un tipo nuevo de contexto no pueda caer en la rama de álbum de una
/// de ellas (`playlist` ya lo hizo, M9 C9).
library;

import '../../app/routing/routes.dart';
import '../../domain/recent_context.dart';
import '../../ui/strings/app_strings.dart';

String recentContextRoute(RecentContext context) => switch (context.kind) {
  RecentContextKind.album => Routes.albumPage(context.id),
  RecentContextKind.artist => Routes.catalogArtist(context.id),
  RecentContextKind.playlist => Routes.playlist(context.id),
  // Liked Songs real (C15, D-196): la pantalla en móvil, la pestaña en escritorio.
  RecentContextKind.likedSongs => Routes.libraryLiked,
  RecentContextKind.externalAlbum => Routes.albumPageFromBrowseId(context.id),
};

/// Liked no trae título del servidor (es una por usuario, sin nombre propio):
/// el texto lo pone la interfaz.
String recentContextTitle(RecentContext context) =>
    context.kind == RecentContextKind.likedSongs
    ? AppStrings.playingFromLikedSongs
    : context.title;
