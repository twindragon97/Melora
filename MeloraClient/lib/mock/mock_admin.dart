/// Datos de administración: usuarios gestionados, invitaciones,
/// almacenamiento de instancia, cola global de descargas y proveedores.
///
/// Hueco de dominio: `Invitation` no tiene un campo para el email o nombre
/// de la persona invitada (`domain/admin.dart` solo guarda `id`, `code`,
/// `role` y fechas/flags). No hay forma de representar "la invitación de
/// ana" salvo dejándolo dicho en el `code` y en este comentario: la
/// invitación válida de más abajo es la de ana, identificable solo por
/// convención de nombre de variable y por el código, no por un campo real
/// del dominio.
///
/// Los proveedores que se listan son los **puertos reales de v1** descritos
/// en ADR-0002, no marcas inventadas: catálogo y búsqueda, adquisición de
/// audio, importación de playlists y recomendaciones. YouTube Music aparece
/// dos veces porque cubre dos puertos distintos con configuración distinta
/// (`D-02`, `D-29`: Melora intenta primero sin credenciales, así que el
/// puerto de audio puede estar sin configurar y el de catálogo funcionando).
/// Así los cuatro valores de `ProviderConfigState` quedan representados sin
/// prometer ningún proveedor que Melora no tenga.
library;

import 'mock_clock.dart';
import 'mock_users.dart';

import '../domain/admin.dart';
import '../domain/download.dart';
import '../domain/user.dart';

/// Los tres usuarios activos vistos desde Administración. `luis` está
/// desactivado para poder ver ese estado.
final List<ManagedUser> managedUsers = <ManagedUser>[
  ManagedUser(
    user: joel,
    isDisabled: false,
    lastSeenAt: MockClock.minutesAgo(4),
  ),
  ManagedUser(
    user: marta,
    isDisabled: false,
    lastSeenAt: MockClock.hoursAgo(2),
  ),
  ManagedUser(user: luis, isDisabled: true, lastSeenAt: MockClock.daysAgo(30)),
];

/// Invitación válida: es la de ana (Invited, ver el hueco de dominio en la
/// cabecera de este fichero).
final Invitation validInvitation = Invitation(
  id: 'invite-ana',
  code: 'INVITE-ANA-B7K2',
  role: Role.listener,
  createdAt: MockClock.daysAgo(2),
  expiresAt: MockClock.daysFromNow(5),
  isRevoked: false,
  isUsed: false,
);

final Invitation expiredInvitation = Invitation(
  id: 'invite-expired',
  code: 'INVITE-EXPIRED-4F9Q',
  role: Role.listener,
  createdAt: MockClock.daysAgo(20),
  expiresAt: MockClock.daysAgo(6),
  isRevoked: false,
  isUsed: false,
);

final Invitation revokedInvitation = Invitation(
  id: 'invite-revoked',
  code: 'INVITE-REVOKED-9X2L',
  role: Role.admin,
  createdAt: MockClock.daysAgo(10),
  expiresAt: MockClock.daysFromNow(4),
  isRevoked: true,
  isUsed: false,
);

final Invitation usedInvitation = Invitation(
  id: 'invite-used',
  code: 'INVITE-USED-2C8H',
  role: Role.listener,
  createdAt: MockClock.daysAgo(60),
  expiresAt: MockClock.daysAgo(46),
  isRevoked: false,
  isUsed: true,
);

final List<Invitation> invitations = <Invitation>[
  validInvitation,
  expiredInvitation,
  revokedInvitation,
  usedInvitation,
];

/// Estadísticas de **instancia** (no confundir con los contadores de "Your
/// library", que son del usuario y viven en `mock_library.dart`, `D-03`).
const StorageStats instanceStorageStats = StorageStats(
  totalBytes: 1200000000000, // 1.2 TB
  audioBytes: 1150000000000,
  artworkBytes: 50000000000,
  trackCount: 12480,
  albumCount: 186,
);

/// Cola global de descargas con atribución (qué usuario pidió cada una).
/// Mantenida a mano en paralelo a `requestersByTrackId` de
/// `mock_catalog.dart`: ese mapa es la vista ligera de privacidad
/// (quién puede ver el estado real); esta lista es la vista detallada de
/// Administración (con id de solicitud y fecha). Representan las mismas
/// solicitudes; si se edita una hay que revisar la otra.
final List<DownloadRequest> globalDownloadQueue = <DownloadRequest>[
  DownloadRequest(
    id: 'dl-req-1',
    trackId: 'track-welcome',
    requestedByUserId: joel.id,
    requestedAt: MockClock.hoursAgo(3),
  ),
  DownloadRequest(
    id: 'dl-req-2',
    trackId: 'track-rhapsody',
    requestedByUserId: joel.id,
    requestedAt: MockClock.hoursAgo(5),
  ),
  DownloadRequest(
    id: 'dl-req-3',
    trackId: 'track-master-of-puppets',
    requestedByUserId: joel.id,
    requestedAt: MockClock.hoursAgo(2),
  ),
  DownloadRequest(
    id: 'dl-req-4',
    trackId: 'track-stairway-to-heaven',
    requestedByUserId: joel.id,
    requestedAt: MockClock.minutesAgo(9),
  ),
  DownloadRequest(
    id: 'dl-req-5',
    trackId: 'track-fade-to-black',
    requestedByUserId: marta.id,
    requestedAt: MockClock.hoursAgo(1),
  ),
  DownloadRequest(
    id: 'dl-req-6',
    trackId: 'track-the-song-remains-the-same',
    requestedByUserId: joel.id,
    requestedAt: MockClock.minutesAgo(30),
  ),
];

/// Proveedores externos. Nunca guarda el secreto ni una versión enmascarada
/// de él (`D-29`): solo id, nombre, estado y última comprobación.
final List<ProviderStatus> providerStatuses = <ProviderStatus>[
  ProviderStatus(
    id: 'provider-youtube-music-catalog',
    name: 'YouTube Music — catalog & search',
    state: ProviderConfigState.configured,
    lastCheckedAt: MockClock.minutesAgo(5),
  ),
  ProviderStatus(
    id: 'provider-spotify-import',
    name: 'Spotify import',
    state: ProviderConfigState.needsUpdate,
    lastCheckedAt: MockClock.daysAgo(3),
  ),
  ProviderStatus(
    id: 'provider-lastfm',
    name: 'Last.fm',
    state: ProviderConfigState.authError,
    lastCheckedAt: MockClock.hoursAgo(1),
  ),
  ProviderStatus(
    id: 'provider-youtube-music-audio',
    name: 'YouTube Music — audio download',
    state: ProviderConfigState.notConfigured,
    lastCheckedAt: MockClock.daysAgo(10),
  ),
];
