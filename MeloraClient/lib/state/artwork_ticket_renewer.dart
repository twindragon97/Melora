/// Renovación de tickets de carátula que caducan (m27-artwork §3.2 C2b, R-M3).
///
/// Los tickets duran 24 h: una aplicación de escritorio abierta más de un día
/// pintaría con tickets caducados y lo que no esté ya en disco recibiría un
/// `401`. Las portadas avisan aquí cuando usan una carátula que caduca en
/// menos de [kArtworkRenewalLeadTime] (o ya caducó) o cuando su descarga da
/// `401`; las peticiones se juntan en un lote con un pequeño retraso y se
/// mandan por [ArtworkTicketsRepository], que parte en trozos de 200 y fusiona
/// el resultado en el almacén. El ticket nuevo hace recargar a la portada
/// (CF1); la clave en disco es `(artwork_id, perfil)`, así que lo que ya está
/// en disco no se vuelve a descargar.
///
/// Un fallo se anota y no se propaga. Para que un servidor que devuelve
/// tickets igual de cortos, o un fallo persistente, no provoque un bucle, un
/// id no vuelve a renovarse por la vía proactiva antes de
/// [kArtworkRenewalCooldown].
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/artwork_tickets.dart';
import '../domain/server_artwork.dart';
import 'artwork_tickets_provider.dart';
import 'session_controller.dart';
import 'session_ending.dart';

/// Un ticket que caduca en menos que esto se renueva al usarlo.
const Duration kArtworkRenewalLeadTime = Duration(hours: 1);

/// Espera para juntar en un lote las portadas que aparecen a la vez.
const Duration kArtworkRenewalDebounce = Duration(milliseconds: 200);

/// Mínimo entre dos renovaciones proactivas del mismo id.
const Duration kArtworkRenewalCooldown = Duration(minutes: 5);

class ArtworkTicketRenewer {
  ArtworkTicketRenewer({
    required Future<ArtworkRenewalResult> Function(List<String> ids) renew,
    required DateTime Function() now,
  }) : _renew = renew,
       _now = now;

  final Future<ArtworkRenewalResult> Function(List<String> ids) _renew;
  final DateTime Function() _now;

  final Set<String> _queued = <String>{};
  final Set<String> _inFlight = <String>{};
  final Map<String, DateTime> _lastProactive = <String, DateTime>{};
  Timer? _debounce;
  bool _isDisposed = false;

  /// Proactivo: encola [artwork] si su ticket caduca pronto o ya caducó.
  /// Una carátula sin URL o sin caducidad no tiene nada que renovar.
  void requestIfExpiring(ServerArtwork artwork) {
    final DateTime? expiresAt = artwork.expiresAt;
    if (artwork.urlTemplate == null || expiresAt == null) return;
    final DateTime now = _now();
    if (expiresAt.isAfter(now.add(kArtworkRenewalLeadTime))) return;
    final DateTime? last = _lastProactive[artwork.artworkId];
    if (last != null && now.difference(last) < kArtworkRenewalCooldown) return;
    _enqueue(artwork.artworkId);
  }

  /// Reactivo: la descarga dio `401`. Quien llama decide que solo ocurra una
  /// vez; aquí no se aplica el enfriamiento.
  void renewAfterUnauthorized(String artworkId) => _enqueue(artworkId);

  void _enqueue(String artworkId) {
    if (_isDisposed) return;
    if (_queued.contains(artworkId) || _inFlight.contains(artworkId)) return;
    _queued.add(artworkId);
    _debounce ??= Timer(kArtworkRenewalDebounce, _flush);
  }

  Future<void> _flush() async {
    _debounce = null;
    final List<String> ids = _queued.toList(growable: false);
    _queued.clear();
    if (ids.isEmpty || _isDisposed) return;
    final DateTime now = _now();
    for (final String id in ids) {
      _lastProactive[id] = now;
    }
    _inFlight.addAll(ids);
    try {
      final ArtworkRenewalResult result = await _renew(ids);
      if (result is ArtworkRenewalFailure) {
        debugPrint('ArtworkTicketRenewer: renovación fallida: ${result.code}');
      }
    } catch (error) {
      debugPrint('ArtworkTicketRenewer: renovación fallida: $error');
    } finally {
      _inFlight.removeAll(ids);
    }
  }

  void dispose() {
    _isDisposed = true;
    _debounce?.cancel();
    _debounce = null;
    _queued.clear();
    _lastProactive.clear();
  }
}

/// Reloj del renovador; las pruebas lo sustituyen.
final Provider<DateTime Function()> artworkRenewalClockProvider =
    Provider<DateTime Function()>((Ref ref) => DateTime.now);

final Provider<ArtworkTicketRenewer> artworkTicketRenewerProvider =
    Provider<ArtworkTicketRenewer>((Ref ref) {
      final ArtworkTicketRenewer renewer = ArtworkTicketRenewer(
        now: ref.watch(artworkRenewalClockProvider),
        renew: (List<String> ids) async {
          // CF14: con el cierre en curso no se renueva nada.
          if (ref.read(sessionEndingProvider)) {
            return const ArtworkRenewalFailure(ArtworkRenewalErrorCode.network);
          }
          final String? baseUrl = ref
              .read(sessionControllerProvider)
              .server
              ?.url;
          if (baseUrl == null) {
            return const ArtworkRenewalFailure(ArtworkRenewalErrorCode.network);
          }
          return ref
              .read(artworkTicketsRepositoryProvider)
              .renew(baseUrl: baseUrl, artworkIds: ids);
        },
      );
      ref.onDispose(renewer.dispose);
      return renewer;
    });
