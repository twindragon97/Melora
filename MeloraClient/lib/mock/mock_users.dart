/// Usuarios, sesiones y servidor de la instancia mock de M0.
///
/// La versión de producto (1.6.2) vive en `ServerInfo.serverVersion` y **no**
/// se mete dentro de `apiVersion` ni de `minimumClientVersion`, que significan
/// otra cosa. Solo se conoce con sesión iniciada (`D-23`).
library;

import 'mock_clock.dart';

import '../domain/session.dart';
import '../domain/user.dart';
import 'mock_permissions.dart';

final User joel = User(
  id: 'user-joel',
  username: 'joel',
  displayName: 'Joel',
  email: 'joel@melora.io',
  role: Role.owner,
  permissions: mockRolePermissions[Role.owner]!,
  avatarArtworkId: null,
  memberSince: MockClock.daysAgo(420),
  // Contador de la biblioteca DEL USUARIO (`D-03`), no de la instancia:
  // cifra ilustrativa, coherente en orden de magnitud con sus likes,
  // playlists y álbumes guardados de `mock_library.dart`.
  trackCount: 96,
);

final User marta = User(
  id: 'user-marta',
  username: 'marta',
  displayName: 'Marta',
  email: 'marta@melora.io',
  role: Role.admin,
  permissions: mockRolePermissions[Role.admin]!,
  avatarArtworkId: null,
  memberSince: MockClock.daysAgo(300),
  trackCount: 342,
);

final User luis = User(
  id: 'user-luis',
  username: 'luis',
  displayName: 'Luis',
  email: 'luis@melora.io',
  role: Role.listener,
  permissions: mockRolePermissions[Role.listener]!,
  avatarArtworkId: null,
  memberSince: MockClock.daysAgo(120),
  trackCount: 12,
);

/// Servidor de la instancia mock.
///
/// La versión de producto (1.6.2) va en `ServerInfo.serverVersion`, que es
/// nulo mientras no haya sesión: `D-23` limita lo que el servidor expone sin
/// autenticar a `productId`, `apiVersion`, `minimumClientVersion`,
/// `serverName` y `authenticationRequired`.
const ServerInfo currentServerInfo = ServerInfo(
  productId: 'melora-server',
  apiVersion: 'v1',
  minimumClientVersion: '1.0.0',
  serverName: 'music.melora.io',
  authenticationRequired: true,
  url: 'https://music.melora.io',
);
