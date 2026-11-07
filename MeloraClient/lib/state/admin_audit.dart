import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_audit_repository.dart';
import 'session_controller.dart';

/// Filtros del registro (11 / D11). Son de selección única, como los chips del
/// diseño; «Invites» no está hasta M24a-3, que es cuando existen esos eventos.
enum AuditFilter {
  all,
  accounts,
  signIns,
  lastSevenDays;

  /// `action_family` que se envía al servidor, o `null` si el filtro no lo usa.
  String? get actionFamily => switch (this) {
    AuditFilter.accounts => 'users',
    AuditFilter.signIns => 'auth',
    _ => null,
  };
}

/// Ventana de «Last 7 days».
const Duration auditRecentWindow = Duration(days: 7);

/// Qué enseña la pantalla. [failure] distingue el error de la primera página
/// (la lista se sustituye por el error) del de «Load more» (la lista se
/// conserva y el error va debajo).
class AdminAuditState {
  const AdminAuditState({
    required this.filter,
    this.occurredFrom,
    this.events = const <AuditEvent>[],
    this.nextCursor,
    this.isLoading = true,
    this.isLoadingMore = false,
    this.failure,
  });

  final AuditFilter filter;

  /// Cota inferior de «Last 7 days», fijada con la primera página para que
  /// las siguientes paginen sobre el mismo conjunto.
  final DateTime? occurredFrom;
  final List<AuditEvent> events;
  final String? nextCursor;

  /// Primera página del filtro actual en curso.
  final bool isLoading;
  final bool isLoadingMore;
  final AuditPageResult? failure;

  bool get hasMore => nextCursor != null;
}

class AdminAuditController extends Notifier<AdminAuditState> {
  /// Descarta la respuesta de una petición anterior si el filtro cambió o se
  /// reintentó mientras volaba.
  int _generation = 0;

  @override
  AdminAuditState build() {
    Future<void>.microtask(() => _loadFirstPage(AuditFilter.all));
    return const AdminAuditState(filter: AuditFilter.all);
  }

  Future<void> select(AuditFilter filter) => _loadFirstPage(filter);

  /// «Try again» de la primera página.
  Future<void> retry() => _loadFirstPage(state.filter);

  Future<void> loadMore() async {
    final String? cursor = state.nextCursor;
    if (cursor == null || state.isLoadingMore || state.isLoading) {
      return;
    }
    final int generation = _generation;
    state = AdminAuditState(
      filter: state.filter,
      occurredFrom: state.occurredFrom,
      events: state.events,
      nextCursor: cursor,
      isLoading: false,
      isLoadingMore: true,
    );
    final AuditPageResult result = await _fetch(
      state.filter,
      cursor,
      state.occurredFrom,
    );
    if (!ref.mounted || generation != _generation) {
      return;
    }
    state = switch (result) {
      AuditPageLoaded(:final events, :final nextCursor) => AdminAuditState(
        filter: state.filter,
        occurredFrom: state.occurredFrom,
        events: <AuditEvent>[...state.events, ...events],
        nextCursor: nextCursor,
        isLoading: false,
      ),
      _ => AdminAuditState(
        filter: state.filter,
        occurredFrom: state.occurredFrom,
        events: state.events,
        nextCursor: cursor,
        isLoading: false,
        failure: result,
      ),
    };
  }

  Future<void> _loadFirstPage(AuditFilter filter) async {
    final int generation = ++_generation;
    final DateTime? occurredFrom = filter == AuditFilter.lastSevenDays
        ? DateTime.now().toUtc().subtract(auditRecentWindow)
        : null;
    state = AdminAuditState(filter: filter, occurredFrom: occurredFrom);
    final AuditPageResult result = await _fetch(filter, null, occurredFrom);
    if (!ref.mounted || generation != _generation) {
      return;
    }
    state = switch (result) {
      AuditPageLoaded(:final events, :final nextCursor) => AdminAuditState(
        filter: filter,
        occurredFrom: occurredFrom,
        events: events,
        nextCursor: nextCursor,
        isLoading: false,
      ),
      _ => AdminAuditState(
        filter: filter,
        occurredFrom: occurredFrom,
        isLoading: false,
        failure: result,
      ),
    };
  }

  Future<AuditPageResult> _fetch(
    AuditFilter filter,
    String? cursor,
    DateTime? occurredFrom,
  ) {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return Future<AuditPageResult>.value(const AuditPageFailure());
    }
    return ref
        .read(adminAuditRepositoryProvider)
        .fetch(
          baseUrl: baseUrl,
          actionFamily: filter.actionFamily,
          occurredFrom: occurredFrom,
          cursor: cursor,
        );
  }
}

/// `autoDispose`: al salir de la pantalla se descarta y la siguiente visita
/// vuelve a «All» y pregunta de nuevo.
final adminAuditProvider =
    NotifierProvider.autoDispose<AdminAuditController, AdminAuditState>(
      AdminAuditController.new,
    );
