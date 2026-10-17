/// Tipos de navegación que no encajan en `Track`, `Album`, `Artist` ni
/// `Playlist` pero que sí son modelo de dominio: los consumen `state/` y
/// `features/`, así que no pueden vivir en `mock/`.
///
/// Dart puro: este fichero no importa Flutter.
library;

/// Una categoría de la rejilla "Browse" de la pantalla de búsqueda.
///
/// No es un `Album`, ni un `Artist`, ni una `Playlist`: `D-13` deja claro que
/// los tiles de Browse representan géneros o categorías y son **independientes**
/// de los mixes personalizados.
class BrowseTile {
  const BrowseTile({required this.id, required this.title, this.artworkId});

  final String id;
  final String title;
  final String? artworkId;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is BrowseTile &&
          other.id == id &&
          other.title == title &&
          other.artworkId == artworkId;

  @override
  int get hashCode => Object.hash(id, title, artworkId);

  @override
  String toString() => 'BrowseTile($id)';
}
