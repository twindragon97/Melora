/// Modelos de administración. Dart puro: prohibido importar Flutter en
/// `domain/`.
library;

import 'user.dart';

/// Un usuario visto desde el panel de administración.
class ManagedUser {
  const ManagedUser({
    required this.user,
    required this.isDisabled,
    required this.lastSeenAt,
  });

  final User user;
  final bool isDisabled;
  final DateTime lastSeenAt;

  ManagedUser copyWith({User? user, bool? isDisabled, DateTime? lastSeenAt}) {
    return ManagedUser(
      user: user ?? this.user,
      isDisabled: isDisabled ?? this.isDisabled,
      lastSeenAt: lastSeenAt ?? this.lastSeenAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ManagedUser &&
        other.user == user &&
        other.isDisabled == isDisabled &&
        other.lastSeenAt == lastSeenAt;
  }

  @override
  int get hashCode => Object.hash(user, isDisabled, lastSeenAt);

  @override
  String toString() =>
      'ManagedUser(user: ${user.username}, isDisabled: $isDisabled)';
}

/// Una invitación pendiente o ya usada.
class Invitation {
  const Invitation({
    required this.id,
    required this.code,
    required this.role,
    required this.createdAt,
    required this.expiresAt,
    required this.isRevoked,
    required this.isUsed,
    this.inviteeEmail,
  });

  final String id;
  final String code;
  final Role role;
  final DateTime createdAt;
  final DateTime expiresAt;
  final bool isRevoked;
  final bool isUsed;

  /// Email al que se envió la invitación, cuando se conoce. Es lo que permite
  /// mostrar en Administración a un invitado que todavía no es usuario activo.
  final String? inviteeEmail;

  /// Sigue pudiendo usarse: ni revocada, ni usada, ni caducada en [now].
  bool isPendingAt(DateTime now) =>
      !isRevoked && !isUsed && expiresAt.isAfter(now);

  Invitation copyWith({
    String? id,
    String? code,
    Role? role,
    DateTime? createdAt,
    DateTime? expiresAt,
    bool? isRevoked,
    String? inviteeEmail,
    bool? isUsed,
  }) {
    return Invitation(
      id: id ?? this.id,
      code: code ?? this.code,
      role: role ?? this.role,
      createdAt: createdAt ?? this.createdAt,
      expiresAt: expiresAt ?? this.expiresAt,
      isRevoked: isRevoked ?? this.isRevoked,
      inviteeEmail: inviteeEmail ?? this.inviteeEmail,
      isUsed: isUsed ?? this.isUsed,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Invitation &&
        other.id == id &&
        other.code == code &&
        other.role == role &&
        other.createdAt == createdAt &&
        other.expiresAt == expiresAt &&
        other.isRevoked == isRevoked &&
        other.isUsed == isUsed &&
        other.inviteeEmail == inviteeEmail;
  }

  @override
  int get hashCode => Object.hash(
    id,
    code,
    role,
    createdAt,
    expiresAt,
    isRevoked,
    isUsed,
    inviteeEmail,
  );

  @override
  String toString() => 'Invitation(id: $id, role: $role, isUsed: $isUsed)';
}

/// Estadísticas de almacenamiento de la instancia.
class StorageStats {
  const StorageStats({
    required this.totalBytes,
    required this.audioBytes,
    required this.artworkBytes,
    required this.trackCount,
    required this.albumCount,
  });

  final int totalBytes;
  final int audioBytes;
  final int artworkBytes;
  final int trackCount;
  final int albumCount;

  StorageStats copyWith({
    int? totalBytes,
    int? audioBytes,
    int? artworkBytes,
    int? trackCount,
    int? albumCount,
  }) {
    return StorageStats(
      totalBytes: totalBytes ?? this.totalBytes,
      audioBytes: audioBytes ?? this.audioBytes,
      artworkBytes: artworkBytes ?? this.artworkBytes,
      trackCount: trackCount ?? this.trackCount,
      albumCount: albumCount ?? this.albumCount,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is StorageStats &&
        other.totalBytes == totalBytes &&
        other.audioBytes == audioBytes &&
        other.artworkBytes == artworkBytes &&
        other.trackCount == trackCount &&
        other.albumCount == albumCount;
  }

  @override
  int get hashCode =>
      Object.hash(totalBytes, audioBytes, artworkBytes, trackCount, albumCount);

  @override
  String toString() =>
      'StorageStats(totalBytes: $totalBytes, '
      'trackCount: $trackCount)';
}

/// Estado de configuración de un proveedor externo (por ejemplo, la fuente
/// de adquisición de audio). **Nunca** guarda el secreto ni una versión
/// enmascarada de él: solo si está configurado y si funciona.
enum ProviderConfigState { configured, notConfigured, needsUpdate, authError }

class ProviderStatus {
  const ProviderStatus({
    required this.id,
    required this.name,
    required this.state,
    required this.lastCheckedAt,
  });

  final String id;
  final String name;
  final ProviderConfigState state;
  final DateTime lastCheckedAt;

  ProviderStatus copyWith({
    String? id,
    String? name,
    ProviderConfigState? state,
    DateTime? lastCheckedAt,
  }) {
    return ProviderStatus(
      id: id ?? this.id,
      name: name ?? this.name,
      state: state ?? this.state,
      lastCheckedAt: lastCheckedAt ?? this.lastCheckedAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ProviderStatus &&
        other.id == id &&
        other.name == name &&
        other.state == state &&
        other.lastCheckedAt == lastCheckedAt;
  }

  @override
  int get hashCode => Object.hash(id, name, state, lastCheckedAt);

  @override
  String toString() => 'ProviderStatus(name: $name, state: $state)';
}
