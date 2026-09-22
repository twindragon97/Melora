import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/admin.dart';
import 'package:melora_client/domain/user.dart';

void main() {
  final DateTime now = DateTime.utc(2026, 9, 16);
  Invitation invitation({
    bool isRevoked = false,
    bool isUsed = false,
    int expiresInDays = 7,
  }) => Invitation(
    id: 'i',
    code: 'INVITE-X',
    role: Role.listener,
    createdAt: now.subtract(const Duration(days: 1)),
    expiresAt: now.add(Duration(days: expiresInDays)),
    isRevoked: isRevoked,
    isUsed: isUsed,
  );

  test('solo cuenta como pendiente la que aún puede usarse', () {
    expect(invitation().isPendingAt(now), isTrue);
    expect(invitation(isRevoked: true).isPendingAt(now), isFalse);
    expect(invitation(isUsed: true).isPendingAt(now), isFalse);
    // Regresión: las caducadas contaban como pendientes en Perfil y Admin.
    expect(invitation(expiresInDays: -1).isPendingAt(now), isFalse);
  });
}
