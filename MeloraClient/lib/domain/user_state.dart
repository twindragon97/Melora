/// Estado privado del usuario sobre una pista.
///
/// Vive junto al objeto de catálogo y no dentro: el contrato separa
/// `user_state` a propósito para que la pertenencia privada
/// no se mezcle con datos globales.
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
