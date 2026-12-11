/// Ajustes → Linked accounts → Last.fm: la tarjeta del prototipo con los siete
/// estados de la vinculación.
///
/// La vinculación la gestiona **MeloraServer**; esta pantalla sólo
/// inicia el flujo y refleja el estado que dice el servidor.
///
/// La espera de la autorización vive **en la misma tarjeta**; las
/// ventajas salen atenuadas con «Coming soon». «Recently scrobbled»
/// cuelga de la tarjeta y sólo se pinta con elementos.
///
/// Feedback: cada botón cambia de texto y se deshabilita al
/// instante (sin doble pulsación); los errores y avisos quedan en la
/// tarjeta, no en un toast; la espera tiene texto y movimiento propios y
/// no se parece a una pausa; los cambios se anuncian; con
/// movimiento reducido el indicador se queda quieto con su texto.
library;

import 'dart:async';
import 'dart:ui' show FlutterView;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/lastfm_repository.dart';
import '../../domain/lastfm.dart';
import '../../domain/track_list.dart' show TrackAction;
import '../../state/lastfm_controller.dart';
import '../../state/lastfm_recent_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../detail/detail_scaffold.dart';
import '../profile/sub_page.dart';

const String _lastFmHomeUrl = 'https://www.last.fm/';

/// Tope de la relectura previa a la hoja de desvincular.
const Duration _disconnectReadLimit = Duration(seconds: 2);

class LastFmScreen extends ConsumerStatefulWidget {
  const LastFmScreen({super.key});

  @override
  ConsumerState<LastFmScreen> createState() => _LastFmScreenState();
}

class _LastFmScreenState extends ConsumerState<LastFmScreen> {
  @override
  void initState() {
    super.initState();
    if (_hasLink(ref.read(lastFmControllerProvider).linkState)) {
      _loadRecent();
    }
  }

  /// Fuera de `initState`/`build`: el notifier no se toca durante el montaje.
  void _loadRecent() {
    unawaited(
      Future<void>.microtask(
        () => ref.read(lastFmRecentProvider.notifier).load(),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final LastFmStatus status = ref.watch(lastFmControllerProvider);
    // El estado puede llegar después de abrir la pantalla (lectura inicial,
    // vinculación en vivo): al pasar a tener vínculo se leen las escuchas.
    ref.listen<LastFmLinkState>(
      lastFmControllerProvider.select((LastFmStatus s) => s.linkState),
      (LastFmLinkState? previous, LastFmLinkState next) {
        if (_hasLink(next) && !_hasLink(previous)) {
          _loadRecent();
        }
      },
    );
    final List<RecentScrobble> recent = ref.watch(lastFmRecentProvider);
    return SubPage(
      title: AppStrings.lastFmTitle,
      largeTitle: true,
      children: <Widget>[
        _LinkCard(status: status),
        // Oculta sin elementos y mientras carga: ni esqueleto ni vacío.
        if (_hasLink(status.linkState) && recent.isNotEmpty)
          _RecentlyScrobbled(items: recent),
      ],
    );
  }
}

/// Las escuchas recientes se ven con `linked` y con `auth_error`.
bool _hasLink(LastFmLinkState? state) =>
    state == LastFmLinkState.linked || state == LastFmLinkState.authError;

/// «Recently scrobbled»: rótulo en mayúsculas pequeñas y las
/// filas de `TrackRow` con "artista · álbum", reproducibles como en History.
class _RecentlyScrobbled extends ConsumerWidget {
  const _RecentlyScrobbled({required this.items});

  final List<RecentScrobble> items;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Semantics(
          header: true,
          label: AppStrings.lastFmRecentTitle,
          excludeSemantics: true,
          child: Text(
            AppStrings.lastFmRecentTitle.toUpperCase(),
            style: AppTypography.fieldLabel.copyWith(
              fontSize: 12.5,
              letterSpacing: 1.1,
              color: AppColors.textFaint,
            ),
          ),
        ),
        const SizedBox(height: 10),
        for (final RecentScrobble scrobble in items)
          TrackRow(
            key: ValueKey<String>(scrobble.listenId),
            item: scrobble.item,
            isNowPlaying: playback.currentTrackId == scrobble.item.track.id,
            isPlaying: playback.isPlayingTrackId(scrobble.item.track.id),
            subtitle: scrobble.item.track.artistAndAlbumLabel,
            onTap: () => handleTrackAction(
              context,
              ref,
              scrobble.item,
              TrackAction.play,
            ),
            onAction: (TrackAction action) =>
                handleTrackAction(context, ref, scrobble.item, action),
            onLongPress: () =>
                showTrackActionSheet(context, ref, scrobble.item),
          ),
      ],
    );
  }
}

/// Qué acción de la tarjeta está en curso.
enum _Action {
  connect,
  confirm,
  openAgain,
  cancel,
  disconnect,
  checkDisconnect,
  openLink,
  retryScrobbles,
  rereadFailed,
}

/// Aviso persistente de la tarjeta, con su acción opcional.
class _Notice {
  const _Notice(
    this.text, {
    this.isError = false,
    this.actionLabel,
    this.onAction,
  });

  final String text;
  final bool isError;
  final String? actionLabel;
  final VoidCallback? onAction;
}

class _LinkCard extends ConsumerStatefulWidget {
  const _LinkCard({required this.status});

  final LastFmStatus status;

  @override
  ConsumerState<_LinkCard> createState() => _LinkCardState();
}

class _LinkCardState extends ConsumerState<_LinkCard> {
  _Action? _busy;
  _Notice? _notice;

  /// Estado del vínculo cuando se levantó el aviso. Un aviso es de un estado:
  /// si el servidor lo cambia (p. ej. vincula por tiempo real), ya no vale.
  LastFmLinkState? _noticeLinkState;

  /// El controlador no distingue «aún no he leído» de «no pude leer»: ambos
  /// son `unknown`. La tarjeta lo sabe porque es ella quien espera la lectura.
  bool _isLoadingStatus = false;

  /// La confirmación silenciosa de la vuelta a primer plano se pinta como un
  /// «I've authorized» en curso. Sólo se llama desde `build`.
  _Action? get _shownBusy =>
      _busy ?? (ref.watch(lastFmSilentCheckProvider) ? _Action.confirm : null);

  LastFmController get _controller =>
      ref.read(lastFmControllerProvider.notifier);

  @override
  void initState() {
    super.initState();
    if (widget.status.linkState == LastFmLinkState.unknown) {
      _isLoadingStatus = true;
      _loadStatus();
    }
  }

  Future<void> _loadStatus() async {
    await _controller.refresh();
    if (mounted) {
      setState(() => _isLoadingStatus = false);
    }
  }

  void _retryLoad() {
    if (_isLoadingStatus) {
      return;
    }
    setState(() {
      _isLoadingStatus = true;
      _notice = null;
    });
    _loadStatus();
  }

  /// «Try again» del aviso de lectura: relee el estado y los scrobbles recientes con el aviso en
  /// «Checking…» y deshabilitado. Las marcas las limpian las lecturas.
  Future<void> _rereadFailed() async {
    if (_busy != null) {
      return;
    }
    setState(() => _busy = _Action.rereadFailed);
    await Future.wait(<Future<void>>[
      _controller.refresh(),
      ref.read(lastFmRecentProvider.notifier).load(),
    ]);
    if (mounted) {
      setState(() => _busy = null);
    }
  }

  Future<void> _perform(
    _Action action,
    Future<LastFmActionResult> Function() run, {
    _Notice? Function(LastFmActionResult result)? noticeFor,
  }) async {
    if (_busy != null) {
      return;
    }
    setState(() {
      _busy = action;
      _notice = null;
    });
    final LastFmActionResult result = await run();
    if (!mounted) {
      return;
    }
    setState(() {
      _busy = null;
      _setNotice(noticeFor?.call(result) ?? _noticeFrom(result));
    });
  }

  /// Los avisos comunes a todas las acciones: un fallo dice su causa y una
  /// URL que no se pudo abrir no se queda en silencio.
  _Notice? _noticeFrom(LastFmActionResult result) {
    switch (result.outcome) {
      case LastFmActionOutcome.failed:
        // Con estos dos el controlador ya releyó el estado y la tarjeta cambió:
        // ese cambio es la respuesta.
        if (result.errorCode == LastFmErrorCode.authError ||
            result.errorCode == LastFmErrorCode.notLinked) {
          return null;
        }
        return _Notice(_errorText(result.errorCode), isError: true);
      case LastFmActionOutcome.urlRejected:
        return _Notice(AppStrings.lastFmUrlRejected, isError: true);
      case LastFmActionOutcome.notOpened:
        final String? url = result.failedUrl;
        return _Notice(
          AppStrings.lastFmNotOpened,
          isError: true,
          actionLabel: url == null ? null : AppStrings.lastFmCopyLink,
          onAction: url == null ? null : () => _copyLink(url),
        );
      case LastFmActionOutcome.notAuthorizedYet:
        return _Notice(AppStrings.lastFmNotAuthorizedYet);
      case LastFmActionOutcome.done:
      case LastFmActionOutcome.discarded:
        return null;
    }
  }

  void _setNotice(_Notice? notice) {
    _notice = notice;
    _noticeLinkState = ref.read(lastFmControllerProvider).linkState;
  }

  Future<void> _copyLink(String url) async {
    await Clipboard.setData(ClipboardData(text: url));
    if (mounted) {
      setState(() => _setNotice(_Notice(AppStrings.lastFmLinkCopied)));
    }
  }

  void _connect() => _perform(_Action.connect, _controller.link);

  void _confirm() => _perform(_Action.confirm, _controller.confirm);

  void _openAgain() =>
      _perform(_Action.openAgain, _controller.openAuthorization);

  void _cancel() => _perform(_Action.cancel, _controller.cancelPending);

  void _openLastFm() =>
      _perform(_Action.openLink, () => _controller.openUrl(_lastFmHomeUrl));

  /// Pulsar «Disconnect»: el botón pasa a «Checking…» al instante
  /// (sin esperar), se relee el estado con un tope y se abre la hoja. Si la lectura cae
  /// o agota el tope, la hoja usa el último valor conocido: el tope existe para
  /// que una red lenta no deje la pulsación sin respuesta.
  Future<void> _confirmDisconnect() async {
    if (_busy != null) {
      return;
    }
    final String? userId = ref.read(sessionControllerProvider).user?.id;
    setState(() {
      _busy = _Action.checkDisconnect;
      _notice = null;
    });
    final bool isFresh = await _controller.refresh().timeout(
      _disconnectReadLimit,
      onTimeout: () => false,
    );
    // Tras el `await`: la tarjeta, el usuario y el vínculo pueden haber cambiado.
    if (!mounted) {
      return;
    }
    setState(() => _busy = null);
    final LastFmStatus current = ref.read(lastFmControllerProvider);
    if (userId != ref.read(sessionControllerProvider).user?.id ||
        !_hasLink(current.linkState)) {
      return;
    }
    // Lectura correcta sin `scrobbling` (servidor antiguo): no hay nada
    // que perder y no se inventa la frase. La genérica es sólo para cuando no
    // se pudo leer y no hay valor previo.
    final int? undelivered = current.scrobbling?.undelivered;
    _showDisconnectSheet(
      current.manageAppsUrl,
      isFresh ? (undelivered ?? 0) : undelivered,
    );
  }

  void _showDisconnectSheet(String? manageAppsUrl, int? undelivered) {
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.lastFmDisconnectConfirmTitle,
      subtitle: AppStrings.lastFmDisconnectConfirmBodyFor(undelivered),
      cancelOnMobile: true,
      children: <Widget>[
        if (manageAppsUrl != null)
          SheetRow(
            title: AppStrings.lastFmManageApps,
            onTap: () {
              closeMeloraSheet(context);
              _perform(
                _Action.openLink,
                () => _controller.openUrl(manageAppsUrl),
              );
            },
          ),
        SheetRow(
          title: AppStrings.lastFmDisconnect,
          destructive: true,
          onTap: () {
            closeMeloraSheet(context);
            _disconnect(manageAppsUrl);
          },
        ),
      ],
    );
  }

  /// Pulsar «Retry»: la hoja abre al instante, y siempre avisa.
  void _confirmRetry(int count) {
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.lastFmRetryTitle(count),
      subtitle: AppStrings.lastFmRetryBody,
      cancelOnMobile: true,
      children: <Widget>[
        SheetRow(
          title: AppStrings.lastFmRetryAnyway,
          onTap: () {
            closeMeloraSheet(context);
            _retryScrobbles();
          },
        ),
      ],
    );
  }

  void _retryScrobbles() {
    // Antes del `await`: el contexto puede no estar montado cuando conteste.
    final FlutterView view = View.of(context);
    final TextDirection textDirection = Directionality.of(context);
    _perform(
      _Action.retryScrobbles,
      () async {
        final LastFmActionResult result = await _controller.retryScrobbles();
        final int? queued = result.queuedCount;
        if (result.outcome == LastFmActionOutcome.done &&
            queued != null &&
            queued > 0) {
          // Se anuncia sin mover el foco.
          unawaited(
            SemanticsService.sendAnnouncement(
              view,
              AppStrings.lastFmRetryQueued(queued),
              textDirection,
            ),
          );
        }
        return result;
      },
      noticeFor: (LastFmActionResult result) {
        final LastFmErrorCode? code = result.errorCode;
        final bool isStale =
            code == LastFmErrorCode.authError ||
            code == LastFmErrorCode.notLinked;
        if (result.outcome != LastFmActionOutcome.failed || isStale) {
          return null;
        }
        return _Notice(AppStrings.lastFmRetryFailed, isError: true);
      },
    );
  }

  void _disconnect(String? manageAppsUrl) {
    _perform(
      _Action.disconnect,
      _controller.unlink,
      noticeFor: (LastFmActionResult result) =>
          result.outcome != LastFmActionOutcome.done
          ? null
          : _Notice(
              AppStrings.lastFmDisconnectedNotice,
              actionLabel: manageAppsUrl == null
                  ? null
                  : AppStrings.lastFmManageApps,
              onAction: manageAppsUrl == null
                  ? null
                  : () => _perform(
                      _Action.openLink,
                      () => _controller.openUrl(manageAppsUrl),
                    ),
            ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final LastFmStatus status = widget.status;
    final bool isLoading =
        _isLoadingStatus && status.linkState == LastFmLinkState.unknown;
    final bool isWaiting = status.linkState == LastFmLinkState.pending;
    final _Notice? failureNotice = _failureNotice(status);
    // Cambio de recuentos por tiempo real: la línea cambia sin animación y sólo
    // se anuncia si suben. `previous == null` es la primera lectura.
    final FlutterView view = View.of(context);
    final TextDirection textDirection = Directionality.of(context);
    ref.listen<LastFmScrobbling?>(
      lastFmControllerProvider.select((LastFmStatus s) => s.scrobbling),
      (LastFmScrobbling? previous, LastFmScrobbling? next) {
        final String? text = lastFmIncreaseAnnouncement(previous, next);
        if (text != null) {
          unawaited(
            SemanticsService.sendAnnouncement(view, text, textDirection),
          );
        }
      },
    );
    // El cambio de estado de la sincronización de loved se anuncia sin
    // mover el foco. La primera lectura (previous == null) no se anuncia.
    ref.listen<LastFmLovedSync?>(
      lastFmControllerProvider.select((LastFmStatus s) => s.lovedSync),
      (LastFmLovedSync? previous, LastFmLovedSync? next) {
        if (previous == null || next == null) {
          return;
        }
        if (previous.state == next.state &&
            previous.pausedReason == next.pausedReason) {
          return;
        }
        unawaited(
          SemanticsService.sendAnnouncement(
            view,
            _lovedSyncStateText(next),
            textDirection,
          ),
        );
      },
    );
    final bool hasReadFailed =
        ref.watch(lastFmReadFailedProvider) ||
        ref.watch(lastFmRecentReadFailedProvider);
    final bool isRereading = _busy == _Action.rereadFailed;
    final _Notice? readFailedNotice =
        hasReadFailed && _hasLink(status.linkState)
        ? _Notice(
            AppStrings.lastFmStatusReadFailed,
            isError: true,
            actionLabel: isRereading
                ? AppStrings.lastFmChecking
                : AppStrings.lastFmTryAgain,
            onAction: _busy == null ? _rereadFailed : null,
          )
        : null;
    final _Notice? notice = _noticeLinkState == status.linkState
        ? _notice
        : null;
    final bool isProRequired =
        status.linkState == LastFmLinkState.linked &&
        (status.instance?.proRequired ?? false);
    final _Notice? proRequiredNotice = isProRequired
        ? _Notice(AppStrings.lastFmProRequiredNotice)
        : null;

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        gradient: AppGradients.lastFmCard,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: AppColors.veil(0x14)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Semantics(
            liveRegion: true,
            container: true,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Text(
                  _title(status, isLoading),
                  style: AppTypography.subTitle.copyWith(
                    fontSize: 20,
                    height: 1.25,
                    letterSpacing: -0.6,
                  ),
                ),
                const SizedBox(height: 13),
                Text(
                  _subtitle(status, isLoading),
                  style: AppTypography.body.copyWith(
                    color: AppColors.textSecondary,
                  ),
                ),
              ],
            ),
          ),
          if (isLoading || isWaiting) ...<Widget>[
            const SizedBox(height: 13),
            _WaitingIndicator(
              label: isLoading
                  ? AppStrings.lastFmLoading
                  : _expiryLabel(context, status.pending),
            ),
          ],
          if (failureNotice != null) ...<Widget>[
            const SizedBox(height: 13),
            _NoticeBox(notice: failureNotice),
          ],
          if (notice != null) ...<Widget>[
            const SizedBox(height: 13),
            _NoticeBox(notice: notice),
          ],
          if (readFailedNotice != null) ...<Widget>[
            const SizedBox(height: 13),
            _NoticeBox(notice: readFailedNotice),
          ],
          if (proRequiredNotice != null) ...<Widget>[
            const SizedBox(height: 13),
            _NoticeBox(notice: proRequiredNotice),
          ],
          ..._scrobbleLines(status),
          const SizedBox(height: 13),
          Padding(
            padding: const EdgeInsets.only(bottom: 9),
            child: _Perk(
              label: AppStrings.lastFmPerkScrobbling,
              isAvailable: true,
              isActive: status.linkState == LastFmLinkState.linked,
            ),
          ),
          Padding(
            padding: const EdgeInsets.only(bottom: 9),
            child: _Perk(
              label: AppStrings.lastFmPerkRecommendations,
              isAvailable: true,
              isActive: status.linkState == LastFmLinkState.linked &&
                  !isProRequired,
            ),
          ),
          Padding(
            padding: const EdgeInsets.only(bottom: 9),
            child: _LovedSyncPerk(
              sync: status.lovedSync,
              canSync: status.linkState == LastFmLinkState.linked,
              isProRequired: isProRequired,
            ),
          ),
          // Prototipo: hueco de 13 más `margin-top: 4` = 17 hasta el botón; 9 ya
          // los pone el padding de la última ventaja.
          const SizedBox(height: 8),
          ..._buttons(status, isLoading),
          const SizedBox(height: 14),
          _PoweredBy(onPressed: _shownBusy == null ? _openLastFm : null),
        ],
      ),
    );
  }

  /// Líneas de estado de scrobbling: sólo con `linked` o `auth_error` y con
  /// recuentos. Sin «Retry» en `auth_error`; nada sobre `pending` (lo normal no se
  /// enseña).
  List<Widget> _scrobbleLines(LastFmStatus status) {
    final LastFmScrobbling? counts = status.scrobbling;
    final bool hasLink =
        status.linkState == LastFmLinkState.linked ||
        status.linkState == LastFmLinkState.authError;
    if (counts == null || !hasLink) {
      return const <Widget>[];
    }
    final bool canRetry = status.linkState == LastFmLinkState.linked;
    final bool isRetrying = _shownBusy == _Action.retryScrobbles;
    return <Widget>[
      if (counts.unconfirmed > 0) ...<Widget>[
        const SizedBox(height: 13),
        _ScrobbleLine(
          icon: Icons.warning_amber_rounded,
          color: AppColors.warningLight,
          text: AppStrings.lastFmUnconfirmed(counts.unconfirmed),
          actionLabel: !canRetry
              ? null
              : isRetrying
              ? AppStrings.lastFmRetrying
              : AppStrings.lastFmRetry,
          onAction: _shownBusy == null
              ? () => _confirmRetry(counts.unconfirmed)
              : null,
        ),
      ],
      if (counts.discarded > 0) ...<Widget>[
        const SizedBox(height: 13),
        _ScrobbleLine(
          icon: Icons.remove_circle_outline_rounded,
          color: AppColors.textSecondary,
          text: AppStrings.lastFmDiscarded(counts.discarded),
          semanticsLabel: AppStrings.lastFmDiscardedLabel(counts.discarded),
        ),
      ],
    ];
  }

  List<Widget> _buttons(LastFmStatus status, bool isLoading) {
    final _Action? shownBusy = _shownBusy;
    final bool isIdle = shownBusy == null;
    String busyOr(_Action action, String idle, String busy) =>
        shownBusy == action ? busy : idle;

    final List<Widget> buttons = switch (status.linkState) {
      _ when isLoading => <Widget>[],
      LastFmLinkState.notConfigured => <Widget>[
        _CardButton(label: AppStrings.lastFmConnect, onPressed: null),
      ],
      LastFmLinkState.notLinked => <Widget>[
        _CardButton(
          label: busyOr(
            _Action.connect,
            AppStrings.lastFmConnect,
            AppStrings.lastFmConnecting,
          ),
          onPressed: isIdle ? _connect : null,
        ),
        if (status.lastFailure != null)
          _CardButton(
            label: busyOr(
              _Action.cancel,
              AppStrings.lastFmDismiss,
              AppStrings.lastFmCancelling,
            ),
            style: _ButtonStyle.ghost,
            onPressed: isIdle ? _cancel : null,
          ),
      ],
      LastFmLinkState.pending => <Widget>[
        _CardButton(
          label: busyOr(
            _Action.confirm,
            AppStrings.lastFmIAuthorized,
            AppStrings.lastFmChecking,
          ),
          onPressed: isIdle ? _confirm : null,
        ),
        _CardButton(
          label: busyOr(
            _Action.openAgain,
            AppStrings.lastFmOpenAgain,
            AppStrings.lastFmOpening,
          ),
          style: _ButtonStyle.ghost,
          onPressed: isIdle ? _openAgain : null,
        ),
        _CardButton(
          label: busyOr(
            _Action.cancel,
            AppStrings.lastFmCancelLink,
            AppStrings.lastFmCancelling,
          ),
          style: _ButtonStyle.ghost,
          onPressed: isIdle ? _cancel : null,
        ),
      ],
      LastFmLinkState.linked => <Widget>[_disconnectButton(isIdle)],
      LastFmLinkState.authError => <Widget>[
        _CardButton(
          label: busyOr(
            _Action.connect,
            AppStrings.lastFmReconnect,
            AppStrings.lastFmConnecting,
          ),
          onPressed: isIdle ? _connect : null,
        ),
        _disconnectButton(isIdle, style: _ButtonStyle.ghost),
      ],
      LastFmLinkState.unknown => <Widget>[
        _CardButton(label: AppStrings.lastFmTryAgain, onPressed: _retryLoad),
      ],
    };
    return <Widget>[
      for (int i = 0; i < buttons.length; i++) ...<Widget>[
        if (i != 0) const SizedBox(height: 10),
        buttons[i],
      ],
    ];
  }

  Widget _disconnectButton(
    bool isIdle, {
    _ButtonStyle style = _ButtonStyle.destructive,
  }) {
    return _CardButton(
      label: switch (_busy) {
        _Action.disconnect => AppStrings.lastFmDisconnecting,
        _Action.checkDisconnect => AppStrings.lastFmChecking,
        _ => AppStrings.lastFmDisconnect,
      },
      style: style,
      onPressed: isIdle ? _confirmDisconnect : null,
    );
  }

  String _title(LastFmStatus status, bool isLoading) {
    if (isLoading) {
      return AppStrings.lastFmLoadingTitle;
    }
    return switch (status.linkState) {
      LastFmLinkState.notConfigured => AppStrings.lastFmNotConfiguredTitle,
      LastFmLinkState.notLinked => AppStrings.lastFmConnectTitle,
      LastFmLinkState.pending => AppStrings.lastFmWaitingTitle,
      LastFmLinkState.linked => AppStrings.lastFmConnectedAs(
        status.username ?? '',
      ),
      LastFmLinkState.authError => AppStrings.lastFmAuthErrorTitle,
      LastFmLinkState.unknown => AppStrings.lastFmUnknownTitle,
    };
  }

  String _subtitle(LastFmStatus status, bool isLoading) {
    if (isLoading) {
      return '';
    }
    return switch (status.linkState) {
      LastFmLinkState.notConfigured => _notConfiguredSub(status),
      LastFmLinkState.notLinked => AppStrings.lastFmConnectSub,
      LastFmLinkState.pending => AppStrings.lastFmWaitingSub,
      LastFmLinkState.linked => AppStrings.lastFmConnectedSub,
      LastFmLinkState.authError => AppStrings.lastFmAuthErrorSub,
      LastFmLinkState.unknown => AppStrings.lastFmUnknownSub,
    };
  }

  /// Sólo quien administra recibe `missingSettings` del servidor: si llega, se
  /// le dice dónde configurarlo.
  String _notConfiguredSub(LastFmStatus status) {
    final List<String>? missing = status.instance?.missingSettings;
    if (missing == null || missing.isEmpty) {
      return AppStrings.lastFmNotConfiguredUserSub;
    }
    return AppStrings.lastFmNotConfiguredAdminSub(missing.join(', '));
  }

  String _expiryLabel(BuildContext context, LastFmPending? pending) {
    if (pending == null) {
      return AppStrings.lastFmWaitingTitle;
    }
    final String time = MaterialLocalizations.of(
      context,
    ).formatTimeOfDay(TimeOfDay.fromDateTime(pending.expiresAt.toLocal()));
    return AppStrings.lastFmExpiresAt(time);
  }

  /// El último intento terminó mal: la marca persiste hasta pulsar «OK» o
  /// volver a conectar.
  _Notice? _failureNotice(LastFmStatus status) {
    if (status.linkState != LastFmLinkState.notLinked) {
      return null;
    }
    final LastFmLinkFailure? failure = status.lastFailure;
    if (failure == null) {
      return null;
    }
    return _Notice(switch (failure) {
      LastFmLinkFailure.expired => AppStrings.lastFmFailureExpired,
      LastFmLinkFailure.alreadyLinkedElsewhere =>
        AppStrings.lastFmFailureAlreadyLinked,
      LastFmLinkFailure.rejected => AppStrings.lastFmFailureRejected,
      LastFmLinkFailure.providerError => AppStrings.lastFmFailureProvider,
      LastFmLinkFailure.unknown => AppStrings.lastFmFailureUnknown,
    }, isError: true);
  }
}

/// Qué se anuncia cuando cambian los recuentos: sólo una subida de
/// `unconfirmed` o de `discarded`, nunca la primera lectura ni una bajada.
@visibleForTesting
String? lastFmIncreaseAnnouncement(
  LastFmScrobbling? previous,
  LastFmScrobbling? next,
) {
  if (previous == null || next == null) {
    return null;
  }
  final List<String> parts = <String>[
    if (next.unconfirmed > previous.unconfirmed)
      AppStrings.lastFmUnconfirmed(next.unconfirmed),
    if (next.discarded > previous.discarded)
      AppStrings.lastFmDiscardedLabel(next.discarded),
  ];
  return parts.isEmpty ? null : parts.join('. ');
}

String _errorText(LastFmErrorCode? code) => switch (code) {
  LastFmErrorCode.notConfigured => AppStrings.lastFmErrorNotConfigured,
  LastFmErrorCode.alreadyLinked => AppStrings.lastFmErrorAlreadyLinked,
  LastFmErrorCode.noPending => AppStrings.lastFmErrorNoPending,
  LastFmErrorCode.unavailable => AppStrings.lastFmErrorUnavailable,
  LastFmErrorCode.instanceRejected => AppStrings.lastFmErrorInstanceRejected,
  LastFmErrorCode.rateLimited => AppStrings.lastFmErrorRateLimited,
  LastFmErrorCode.authError ||
  LastFmErrorCode.notLinked => AppStrings.lastFmErrorUnexpected,
  LastFmErrorCode.network => AppStrings.lastFmErrorNetwork,
  LastFmErrorCode.unexpected ||
  LastFmErrorCode.invalidResponse ||
  null => AppStrings.lastFmErrorUnexpected,
};

bool _isReducedMotion(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

/// Indicador de espera: gira mientras espera y, con movimiento reducido, se
/// queda quieto con su texto. Nunca se parece a una pausa ni a un fallo.
class _WaitingIndicator extends StatelessWidget {
  const _WaitingIndicator({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        SizedBox(
          width: 18,
          height: 18,
          child: _isReducedMotion(context)
              ? Icon(
                  Icons.hourglass_top_rounded,
                  size: 18,
                  color: AppColors.textSecondary,
                )
              : const CircularProgressIndicator(strokeWidth: 2),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            label,
            style: AppTypography.chip.copyWith(color: AppColors.textSecondary),
          ),
        ),
      ],
    );
  }
}

/// Aviso persistente: icono y texto, no sólo color.
class _NoticeBox extends StatelessWidget {
  const _NoticeBox({required this.notice});

  final _Notice notice;

  @override
  Widget build(BuildContext context) {
    final Color color = notice.isError
        ? AppColors.errorLight
        : AppColors.warningLight;
    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.12),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: AppColors.tint(color, 0.35)),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Icon(
              notice.isError
                  ? Icons.error_outline_rounded
                  : Icons.info_outline_rounded,
              size: 18,
              color: color,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    notice.text,
                    style: AppTypography.body.copyWith(
                      color: AppColors.textPrimary,
                    ),
                  ),
                  if (notice.actionLabel != null) ...<Widget>[
                    const SizedBox(height: 6),
                    Semantics(
                      button: notice.onAction != null,
                      enabled: notice.onAction != null,
                      child: GestureDetector(
                        onTap: notice.onAction,
                        child: Text(
                          notice.actionLabel!,
                          style: AppTypography.chip.copyWith(
                            color: notice.onAction != null
                                ? color
                                : AppColors.textSecondary,
                            decoration: TextDecoration.underline,
                          ),
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Línea de estado de scrobbling: icono y texto, no sólo color. Con
/// [actionLabel] lleva el botón «Retry · …» al final, pegado al texto; ocupado,
/// el botón sigue deshabilitado y sólo cambia su texto (sin indicador).
class _ScrobbleLine extends StatelessWidget {
  const _ScrobbleLine({
    required this.icon,
    required this.color,
    required this.text,
    this.semanticsLabel,
    this.actionLabel,
    this.onAction,
  });

  final IconData icon;
  final Color color;
  final String text;
  final String? semanticsLabel;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    final String? actionLabel = this.actionLabel;
    final Widget label = Text(
      text,
      style: AppTypography.chip.copyWith(color: AppColors.textPrimary),
    );
    return Row(
      children: <Widget>[
        Icon(icon, size: 18, color: color),
        const SizedBox(width: 10),
        Flexible(
          child: semanticsLabel == null
              ? label
              : Semantics(
                  container: true,
                  label: semanticsLabel,
                  excludeSemantics: true,
                  child: label,
                ),
        ),
        if (actionLabel != null) ...<Widget>[
          Text(' · ', style: AppTypography.chip.copyWith(color: color)),
          Semantics(
            button: true,
            enabled: onAction != null,
            label: actionLabel,
            onTap: onAction,
            excludeSemantics: true,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: onAction,
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 44),
                child: Center(
                  child: Opacity(
                    opacity: onAction == null ? 0.55 : 1,
                    child: Text(
                      actionLabel,
                      style: AppTypography.chip.copyWith(
                        color: color,
                        decoration: TextDecoration.underline,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }
}

/// Ventaja de la tarjeta. [isAvailable] es si la función existe ya;
/// las que no, llevan «Coming soon». [isActive] la pinta en verde
/// (`#35D6A4`, punto `rgba(53,214,164,.9)` del prototipo); el estado se dice
/// también por semántica, para no depender sólo del color.
class _Perk extends StatelessWidget {
  const _Perk({
    required this.label,
    required this.isAvailable,
    required this.isActive,
  });

  final String label;
  final bool isAvailable;
  final bool isActive;

  static Color get _activeColor => AppColors.success;

  @override
  Widget build(BuildContext context) {
    final String stateLabel = !isAvailable
        ? AppStrings.lastFmComingSoon
        : isActive
        ? AppStrings.lastFmPerkOn
        : AppStrings.lastFmPerkOff;
    return Semantics(
      container: true,
      label: '$label, $stateLabel',
      excludeSemantics: true,
      child: Opacity(
        opacity: isActive ? 1 : 0.55,
        child: Row(
          children: <Widget>[
            Container(
              width: 17,
              height: 17,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: isActive
                    ? _activeColor.withValues(alpha: 0.9)
                    : AppColors.veil(0x24),
              ),
              child: Icon(
                Icons.check_rounded,
                size: 11,
                color: isActive ? Colors.white : AppColors.veil(0xFF),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                label,
                style: AppTypography.chip.copyWith(
                  fontSize: 13,
                  color: isActive ? _activeColor : AppColors.textMuted,
                ),
              ),
            ),
            if (!isAvailable)
              Text(
                AppStrings.lastFmComingSoon,
                style: AppTypography.caption.copyWith(
                  color: AppColors.textFaint,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Subtítulo de estado de la sincronización de loved.
String _lovedSyncStateText(LastFmLovedSync sync) {
  switch (sync.state) {
    case LastFmLovedSyncState.importing:
      if (sync.total <= 0) {
        return AppStrings.lastFmLovedImportingUnknownTotal;
      }
      return AppStrings.lastFmLovedImporting(
        _lovedImportedCount(sync),
        sync.total,
      );
    case LastFmLovedSyncState.syncing:
      return AppStrings.lastFmLovedSyncing;
    case LastFmLovedSyncState.upToDate:
      return AppStrings.lastFmLovedUpToDate(sync.total);
    case LastFmLovedSyncState.paused:
      return switch (sync.pausedReason) {
        LastFmLovedSyncPausedReason.lastFmUnreachable =>
          AppStrings.lastFmLovedPausedUnreachable,
        LastFmLovedSyncPausedReason.lastFmIncomplete =>
          AppStrings.lastFmLovedPausedIncomplete,
        LastFmLovedSyncPausedReason.lastFmProRequired =>
          AppStrings.lastFmLovedPausedProRequired,
        _ => AppStrings.lastFmLovedPaused,
      };
  }
}

/// Todo lo que ya no está `pending`, acotado a `[0, total]`.
int _lovedImportedCount(LastFmLovedSync sync) =>
    (sync.total - sync.pending).clamp(0, sync.total);

/// Plazo de «Sync now» si el `429` no trae un `Retry-After` legible: el límite
/// del servidor (una aceptada cada 5 min).
const Duration _syncNowDefaultWait = Duration(minutes: 5);

/// Fila «Your loved tracks in sync». Sin `loved_sync` (sin vínculo o
/// servidor que aún no lo envía) queda como una ventaja inactiva, igual que las
/// otras filas de la tarjeta sin vínculo, pero ya sin «Coming soon».
///
/// Guarda el estado de «Sync now»: el envío optimista, el plazo de un
/// `429` y la marca de error. [canSync] es falso si el vínculo no está en
/// `linked` (`auth_error`: la tarjeta ya pide reconectar).
class _LovedSyncPerk extends ConsumerStatefulWidget {
  const _LovedSyncPerk({
    required this.sync,
    required this.canSync,
    required this.isProRequired,
  });

  final LastFmLovedSync? sync;
  final bool canSync;

  /// Sin Pro en el servidor la sincronización no puede avanzar: la ventaja
  /// no se pinta activa y no se ofrece «Sync now».
  final bool isProRequired;

  @override
  ConsumerState<_LovedSyncPerk> createState() => _LovedSyncPerkState();
}

class _LovedSyncPerkState extends ConsumerState<_LovedSyncPerk> {
  bool _isSending = false;
  bool _hasSyncFailed = false;

  /// Plazo traído por un `429`; el del `GET` llega en `syncNowAvailableAt`.
  DateTime? _blockedUntil;
  Timer? _wakeUp;

  @override
  void dispose() {
    _wakeUp?.cancel();
    super.dispose();
  }

  /// Un cambio de estado o de última sincronización ya es la respuesta: la
  /// marca «no se pudo» de un intento anterior deja de ser verdad.
  @override
  void didUpdateWidget(_LovedSyncPerk oldWidget) {
    super.didUpdateWidget(oldWidget);
    final LastFmLovedSync? before = oldWidget.sync;
    final LastFmLovedSync? now = widget.sync;
    if (_hasSyncFailed &&
        (before?.state != now?.state ||
            before?.lastSyncedAt != now?.lastSyncedAt)) {
      _hasSyncFailed = false;
    }
  }

  DateTime? _availableAt() {
    // La hora es del servidor: un reloj del dispositivo atrasado no debe
    // deshabilitar el botón más que el límite real.
    final DateTime? serverTime = widget.sync?.syncNowAvailableAt;
    final DateTime cap = DateTime.now().add(_syncNowDefaultWait);
    final DateTime? fromServer = serverTime != null && serverTime.isAfter(cap)
        ? cap
        : serverTime;
    final DateTime? local = _blockedUntil;
    if (fromServer == null || (local != null && local.isAfter(fromServer))) {
      return local;
    }
    return fromServer;
  }

  /// Minutos que faltan, redondeados hacia arriba; `null` si ya puede pulsarse.
  int? _minutesLeft() {
    final DateTime? availableAt = _availableAt();
    if (availableAt == null) {
      return null;
    }
    final Duration left = availableAt.difference(DateTime.now());
    return left <= Duration.zero ? null : (left.inSeconds + 59) ~/ 60;
  }

  /// Vuelve a evaluar «Available in N min» cada minuto y al vencer el plazo.
  void _scheduleWakeUp() {
    _wakeUp?.cancel();
    _wakeUp = null;
    final DateTime? availableAt = _availableAt();
    if (availableAt == null) {
      return;
    }
    final Duration left = availableAt.difference(DateTime.now());
    if (left <= Duration.zero) {
      return;
    }
    _wakeUp = Timer(
      left < const Duration(minutes: 1) ? left : const Duration(minutes: 1),
      () {
        if (mounted) {
          setState(() {});
          _scheduleWakeUp();
        }
      },
    );
  }

  Future<void> _syncNow() async {
    if (_isSending) {
      return;
    }
    // Antes del `await`: el contexto puede no estar montado cuando conteste.
    final FlutterView view = View.of(context);
    final TextDirection textDirection = Directionality.of(context);
    // «Syncing…» deshabilitado al instante, sin esperar al servidor.
    setState(() {
      _isSending = true;
      _hasSyncFailed = false;
    });
    LastFmActionResult? result;
    try {
      result = await ref.read(lastFmControllerProvider.notifier).syncLovedNow();
    } on Object catch (error, stackTrace) {
      // Una excepción inesperada no deja el botón en «Syncing…»: vuelve a
      // habilitarse con la marca de error, pero no se traga.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: error,
          stack: stackTrace,
          library: 'lastfm_screen',
          context: ErrorDescription('while syncing loved tracks now'),
        ),
      );
      result = null;
    }
    if (!mounted) {
      return;
    }
    // `discarded` (cerrojo ocupado por otra acción o cambio de usuario) y lo
    // inesperado son «no se pudo, reintenta»: nunca un revertir mudo.
    final bool isRateLimited =
        result?.outcome == LastFmActionOutcome.failed &&
        result?.errorCode == LastFmErrorCode.rateLimited;
    final bool isStateRefreshed =
        result?.outcome == LastFmActionOutcome.failed &&
        (result?.errorCode == LastFmErrorCode.authError ||
            result?.errorCode == LastFmErrorCode.notLinked);
    final bool hasFailed =
        result?.outcome != LastFmActionOutcome.done &&
        !isRateLimited &&
        !isStateRefreshed;
    // Fuera de `setState`: el repositorio ya acotó `retryAfter` a 1 h.
    final DateTime? blockedUntil = isRateLimited
        ? DateTime.now().add(result?.retryAfter ?? _syncNowDefaultWait)
        : null;
    setState(() {
      _isSending = false;
      _hasSyncFailed = hasFailed;
      if (blockedUntil != null) {
        _blockedUntil = blockedUntil;
      }
    });
    String? announcement;
    if (blockedUntil != null) {
      _scheduleWakeUp();
      announcement = AppStrings.lastFmLovedSyncAvailableIn(_minutesLeft() ?? 1);
    } else if (hasFailed) {
      announcement = AppStrings.lastFmLovedSyncFailed;
    }
    if (announcement != null) {
      unawaited(
        SemanticsService.sendAnnouncement(view, announcement, textDirection),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final LastFmLovedSync? sync = widget.sync;
    if (sync == null) {
      return _Perk(
        label: AppStrings.lastFmPerkLovedTracks,
        isAvailable: true,
        isActive: false,
      );
    }
    final int notAdded = sync.notFound + sync.failed;
    final int? minutesLeft = _minutesLeft();
    // El plazo del `GET` (al abrir la pantalla) también necesita su aviso.
    if (minutesLeft != null && _wakeUp == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _wakeUp == null) {
          _scheduleWakeUp();
        }
      });
    }
    final bool isSyncing =
        _isSending || sync.state == LastFmLovedSyncState.syncing;
    final bool offersSync =
        widget.canSync &&
        !widget.isProRequired &&
        sync.state != LastFmLovedSyncState.importing;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _Perk(
          label: AppStrings.lastFmPerkLovedTracks,
          isAvailable: true,
          isActive: !widget.isProRequired,
        ),
        Padding(
          padding: const EdgeInsets.only(left: 27, top: 6),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              // Sin región viva: el cambio de estado ya se anuncia una vez
              // (el `ref.listen` de `build`, que filtra por estado y motivo);
              // una región viva lo repetiría y anunciaría cada recuento.
              _LovedSyncStateLine(sync: sync),
              if (sync.needsPick > 0) ...<Widget>[
                const SizedBox(height: 4),
                _LovedSyncLine(
                  icon: Icons.touch_app_outlined,
                  color: AppColors.warningLight,
                  text: AppStrings.lastFmLovedNeedPick(sync.needsPick),
                  onTap: () => context.go(Routes.downloads),
                ),
              ],
              if (notAdded > 0) ...<Widget>[
                const SizedBox(height: 4),
                _LovedSyncLine(
                  icon: Icons.info_outline_rounded,
                  color: AppColors.textSecondary,
                  text: AppStrings.lastFmLovedNotAdded(notAdded),
                ),
              ],
              if (_hasSyncFailed) ...<Widget>[
                const SizedBox(height: 4),
                Semantics(
                  liveRegion: true,
                  container: true,
                  child: _LovedSyncLine(
                    icon: Icons.error_outline_rounded,
                    color: AppColors.errorLight,
                    text: AppStrings.lastFmLovedSyncFailed,
                  ),
                ),
              ],
              if (offersSync) ...<Widget>[
                const SizedBox(height: 6),
                _LovedSyncButton(
                  label: isSyncing
                      ? AppStrings.lastFmLovedSyncing
                      : minutesLeft != null
                      ? AppStrings.lastFmLovedSyncAvailableIn(minutesLeft)
                      : AppStrings.lastFmLovedSyncNow,
                  onPressed: isSyncing || minutesLeft != null ? null : _syncNow,
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

/// «Sync now»: botón pequeño de la fila. Deshabilitado se atenúa y se anuncia
/// como no disponible; el texto (no el color) dice por qué.
class _LovedSyncButton extends StatelessWidget {
  const _LovedSyncButton({required this.label, required this.onPressed});

  final String label;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        enabled: onPressed != null,
        label: label,
        onTap: onPressed,
        excludeSemantics: true,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onPressed,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 44),
            child: Opacity(
              opacity: onPressed == null ? 0.45 : 1,
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 14,
                  vertical: 8,
                ),
                decoration: BoxDecoration(
                  color: AppColors.veil(0x14),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.veil(0x24)),
                ),
                child: Text(
                  label,
                  style: AppTypography.chip.copyWith(
                    color: AppColors.veil(0xFF),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Línea de estado: icono (o indicador) y texto, nunca sólo color. El
/// indicador de `syncing` gira y con movimiento reducido pasa a un icono
/// quieto; `paused` lleva siempre su icono y nunca se anima.
class _LovedSyncStateLine extends StatelessWidget {
  const _LovedSyncStateLine({required this.sync});

  final LastFmLovedSync sync;

  @override
  Widget build(BuildContext context) {
    final bool isReduced = _isReducedMotion(context);
    final Widget leading = switch (sync.state) {
      LastFmLovedSyncState.syncing =>
        isReduced
            ? Icon(
                Icons.sync_rounded,
                size: 16,
                color: AppColors.textSecondary,
              )
            : const CircularProgressIndicator(strokeWidth: 2),
      LastFmLovedSyncState.importing => Icon(
        Icons.download_rounded,
        size: 16,
        color: AppColors.textSecondary,
      ),
      LastFmLovedSyncState.upToDate => Icon(
        Icons.check_circle_outline_rounded,
        size: 16,
        color: AppColors.success,
      ),
      LastFmLovedSyncState.paused => Icon(
        Icons.pause_circle_outline_rounded,
        size: 16,
        color: AppColors.warningLight,
      ),
    };
    final bool showsProgress =
        sync.state == LastFmLovedSyncState.importing && sync.total > 0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          children: <Widget>[
            SizedBox(width: 16, height: 16, child: leading),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                _lovedSyncStateText(sync),
                style: AppTypography.caption.copyWith(
                  color: AppColors.textSecondary,
                ),
              ),
            ),
          ],
        ),
        if (showsProgress) ...<Widget>[
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(2),
            child: LinearProgressIndicator(
              minHeight: 3,
              value: _lovedImportedCount(sync) / sync.total,
            ),
          ),
        ],
      ],
    );
  }
}

/// Línea secundaria de la fila de loved. Con [onTap] es un botón de 44 px de
/// alto; sin él es sólo informativa.
class _LovedSyncLine extends StatelessWidget {
  const _LovedSyncLine({
    required this.icon,
    required this.color,
    required this.text,
    this.onTap,
  });

  final IconData icon;
  final Color color;
  final String text;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final Widget content = Row(
      children: <Widget>[
        Icon(icon, size: 16, color: color),
        const SizedBox(width: 8),
        Flexible(
          child: Text(
            text,
            style: AppTypography.caption.copyWith(
              color: color,
              decoration: onTap == null ? null : TextDecoration.underline,
            ),
          ),
        ),
      ],
    );
    if (onTap == null) {
      return content;
    }
    return Semantics(
      button: true,
      label: text,
      onTap: onTap,
      excludeSemantics: true,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44),
          child: Align(alignment: Alignment.centerLeft, child: content),
        ),
      ),
    );
  }
}

/// Atribución obligatoria: texto con enlace, sin logo.
class _PoweredBy extends StatelessWidget {
  const _PoweredBy({required this.onPressed});

  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      link: true,
      child: GestureDetector(
        onTap: onPressed,
        child: Text(
          AppStrings.lastFmPoweredBy,
          textAlign: TextAlign.center,
          style: AppTypography.caption.copyWith(
            decoration: TextDecoration.underline,
          ),
        ),
      ),
    );
  }
}

enum _ButtonStyle { primary, ghost, destructive }

/// Botón de la tarjeta (50 px, radio 15). `onPressed` nulo lo deshabilita:
/// atenuado y anunciado como no disponible, no sólo gris.
class _CardButton extends StatelessWidget {
  const _CardButton({
    required this.label,
    required this.onPressed,
    this.style = _ButtonStyle.primary,
  });

  final String label;
  final VoidCallback? onPressed;
  final _ButtonStyle style;

  @override
  Widget build(BuildContext context) {
    final BoxDecoration decoration = switch (style) {
      _ButtonStyle.primary => BoxDecoration(
        gradient: AppGradients.ctaCyan,
        borderRadius: BorderRadius.circular(15),
      ),
      _ButtonStyle.destructive => BoxDecoration(
        color: AppColors.error.withValues(alpha: 0.9),
        borderRadius: BorderRadius.circular(15),
      ),
      _ButtonStyle.ghost => BoxDecoration(
        color: AppColors.veil(0x14),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: AppColors.veil(0x24)),
      ),
    };
    return Semantics(
      button: true,
      enabled: onPressed != null,
      label: label,
      onTap: onPressed,
      excludeSemantics: true,
      child: GestureDetector(
        onTap: onPressed,
        child: Opacity(
          opacity: onPressed == null ? 0.45 : 1,
          child: Container(
            height: 50,
            alignment: Alignment.center,
            decoration: decoration,
            child: Text(
              label,
              style: AppTypography.button.copyWith(
                fontSize: 14.5,
                color: style == _ButtonStyle.ghost
                    ? AppColors.veil(0xFF)
                    : Colors.white,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
