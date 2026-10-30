/// Ajustes → Linked accounts → Last.fm: la tarjeta del prototipo (M:L655-682,
/// D:L1188) con los siete estados de `m21-lastfm-link.md` §4.2.
///
/// `D-42`: la vinculación la gestiona **MeloraServer**; esta pantalla sólo
/// inicia el flujo y refleja el estado que dice el servidor.
///
/// `D-288`: la espera de la autorización vive **en la misma tarjeta**; las
/// ventajas salen atenuadas con «Coming soon» y «Recently scrobbled» no se
/// pinta hasta M22.
///
/// `ui-feedback-guide.md`: cada botón cambia de texto y se deshabilita al
/// instante (R1, sin doble pulsación); los errores y avisos quedan en la
/// tarjeta, no en un toast (R4); la espera tiene texto y movimiento propios y
/// no se parece a una pausa (R7); los cambios se anuncian (R10); con
/// movimiento reducido el indicador se queda quieto con su texto (R11).
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/lastfm_repository.dart';
import '../../domain/lastfm.dart';
import '../../state/lastfm_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

const String _lastFmHomeUrl = 'https://www.last.fm/';

class LastFmScreen extends ConsumerWidget {
  const LastFmScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus status = ref.watch(lastFmControllerProvider);
    return SubPage(
      title: AppStrings.lastFmTitle,
      largeTitle: true,
      children: <Widget>[_LinkCard(status: status)],
    );
  }
}

/// Qué acción de la tarjeta está en curso.
enum _Action { connect, confirm, openAgain, cancel, disconnect, openLink }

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
      _setNotice(_noticeFrom(result) ?? noticeFor?.call(result));
    });
  }

  /// Los avisos comunes a todas las acciones: un fallo dice su causa y una
  /// URL que no se pudo abrir no se queda en silencio.
  _Notice? _noticeFrom(LastFmActionResult result) {
    switch (result.outcome) {
      case LastFmActionOutcome.failed:
        return _Notice(_errorText(result.errorCode), isError: true);
      case LastFmActionOutcome.urlRejected:
        return const _Notice(AppStrings.lastFmUrlRejected, isError: true);
      case LastFmActionOutcome.notOpened:
        final String? url = result.failedUrl;
        return _Notice(
          AppStrings.lastFmNotOpened,
          isError: true,
          actionLabel: url == null ? null : AppStrings.lastFmCopyLink,
          onAction: url == null ? null : () => _copyLink(url),
        );
      case LastFmActionOutcome.notAuthorizedYet:
        return const _Notice(AppStrings.lastFmNotAuthorizedYet);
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
      setState(() => _setNotice(const _Notice(AppStrings.lastFmLinkCopied)));
    }
  }

  void _connect() => _perform(_Action.connect, _controller.link);

  void _confirm() => _perform(_Action.confirm, _controller.confirm);

  void _openAgain() =>
      _perform(_Action.openAgain, _controller.openAuthorization);

  void _cancel() => _perform(_Action.cancel, _controller.cancelPending);

  void _openLastFm() =>
      _perform(_Action.openLink, () => _controller.openUrl(_lastFmHomeUrl));

  void _confirmDisconnect() {
    final String? manageAppsUrl = widget.status.manageAppsUrl;
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.lastFmDisconnectConfirmTitle,
      subtitle: AppStrings.lastFmDisconnectConfirmBody,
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
    final _Notice? notice = _noticeLinkState == status.linkState
        ? _notice
        : null;

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        gradient: AppGradients.lastFmCard,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: const Color(0x14FFFFFF)),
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
          const SizedBox(height: 13),
          Padding(
            padding: const EdgeInsets.only(bottom: 9),
            child: _Perk(
              label: AppStrings.lastFmPerkScrobbling,
              isAvailable: true,
              isActive: status.linkState == LastFmLinkState.linked,
            ),
          ),
          for (final String perk in const <String>[
            AppStrings.lastFmPerkRecommendations,
            AppStrings.lastFmPerkLovedTracks,
          ])
            Padding(
              padding: const EdgeInsets.only(bottom: 9),
              child: _Perk(label: perk, isAvailable: false, isActive: false),
            ),
          const SizedBox(height: 4),
          ..._buttons(status, isLoading),
          const SizedBox(height: 14),
          _PoweredBy(onPressed: _shownBusy == null ? _openLastFm : null),
        ],
      ),
    );
  }

  List<Widget> _buttons(LastFmStatus status, bool isLoading) {
    final _Action? shownBusy = _shownBusy;
    final bool isIdle = shownBusy == null;
    String busyOr(_Action action, String idle, String busy) =>
        shownBusy == action ? busy : idle;

    final List<Widget> buttons = switch (status.linkState) {
      _ when isLoading => <Widget>[],
      LastFmLinkState.notConfigured => <Widget>[
        const _CardButton(label: AppStrings.lastFmConnect, onPressed: null),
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
      label: _busy == _Action.disconnect
          ? AppStrings.lastFmDisconnecting
          : AppStrings.lastFmDisconnect,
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

String _errorText(LastFmErrorCode? code) => switch (code) {
  LastFmErrorCode.notConfigured => AppStrings.lastFmErrorNotConfigured,
  LastFmErrorCode.alreadyLinked => AppStrings.lastFmErrorAlreadyLinked,
  LastFmErrorCode.noPending => AppStrings.lastFmErrorNoPending,
  LastFmErrorCode.unavailable => AppStrings.lastFmErrorUnavailable,
  LastFmErrorCode.instanceRejected => AppStrings.lastFmErrorInstanceRejected,
  LastFmErrorCode.rateLimited => AppStrings.lastFmErrorRateLimited,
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
              ? const Icon(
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

/// Aviso persistente: icono y texto, no sólo color (R4, R10).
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
                      button: true,
                      child: GestureDetector(
                        onTap: notice.onAction,
                        child: Text(
                          notice.actionLabel!,
                          style: AppTypography.chip.copyWith(
                            color: color,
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

/// Ventaja de la tarjeta (M22 §9.1). [isAvailable] es si la función existe ya;
/// las que no, llevan «Coming soon» (D-288.2). [isActive] la pinta en verde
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

  static const Color _activeColor = AppColors.success;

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
                    : const Color(0x24FFFFFF),
              ),
              child: const Icon(
                Icons.check_rounded,
                size: 11,
                color: Colors.white,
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

/// Atribución obligatoria (D-65, D-288.8): texto con enlace, sin logo.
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
        color: const Color(0x14FFFFFF),
        borderRadius: BorderRadius.circular(15),
        border: Border.all(color: const Color(0x24FFFFFF)),
      ),
    };
    return Semantics(
      button: true,
      enabled: onPressed != null,
      label: label,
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
                fontSize: 14,
                color: Colors.white,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
