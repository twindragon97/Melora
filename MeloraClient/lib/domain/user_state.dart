/// Estado privado del usuario sobre una pista (M8 C9a, `m6-catalog.md` §6.5).
///
/// Vive junto al objeto de catálogo y no dentro: el contrato separa
/// `user_state` a propósito (ADR-0011 §10.4) para que la pertenencia privada
/// no se mezcle con datos globales. Album y Artist tendrán su equivalente en
/// C9b y C9c.
library;

class TrackUserState {
  const TrackUserState({this.isLiked = false});

  final bool isLiked;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is TrackUserState && other.isLiked == isLiked;

  @override
  int get hashCode => isLiked.hashCode;

  @override
  String toString() => 'TrackUserState(isLiked: $isLiked)';
}
