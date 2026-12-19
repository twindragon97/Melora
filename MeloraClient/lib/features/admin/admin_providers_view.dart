/// Pantalla «Providers» de administración.
///
/// Tres filas fijas (YouTube Music, Spotify import, Last.fm) con el estado real
/// de `GET /admin/providers`, sin prioridad, interruptor ni «Add source». El
/// botón «Test» prueba el proveedor y enseña el resultado
/// en la propia fila. Cuando probar no se puede (freno, Last.fm sin
/// configurar, suspendido o con límite) o falta `server.maintenance.run`,
/// queda desactivado y, si hay motivo, la fila lo dice.
///
/// Se relee cada 30 s mientras la pantalla está montada; la espera
/// se pinta como esqueleto y un fallo deja un mensaje persistente con «Try
/// again».
library;

import 'dart:async';
import 'dart:ui' show FlutterView;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_providers_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_providers_provider.dart';
import '../../state/provider_test_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/restricted_state.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_invite_create.dart' show AdminFlowBanner;
import 'admin_server_hub.dart' show ServerBreadcrumb;

/// Cada cuánto se relee el estado mientras la pantalla está visible.
const Duration providersRereadInterval = Duration(seconds: 30);

/// Altura mínima del área pulsable de «Try again».
const double _retryTapHeight = 44;

/// Cuánto dura el acento azul de escritorio tras un Test correcto: lo que dura
/// «just now» / «N s ago» en la fila.
const Duration _liveAccentDuration = Duration(minutes: 1);

/// Sangría de las líneas bajo el título en móvil (icono 36 + hueco 12).
const double _mobileLineIndent = 48;

/// `info`: la caja informativa, solo en escritorio. `banner`: el aviso ámbar
/// persistente de la fila.
enum ProviderLineTone { normal, warn, bad, mono, ok, neutral, info, banner }

class ProviderLine {
  const ProviderLine(this.text, [this.tone = ProviderLineTone.normal]);

  final String text;
  final ProviderLineTone tone;
}

/// Lo que pinta una fila: su chip, sus líneas y, si no se puede probar, por qué.
class ProviderRowContent {
  const ProviderRowContent({
    required this.chip,
    required this.lines,
    this.cantTestReason,
  });

  final ProviderChip chip;
  final List<ProviderLine> lines;
  final String? cantTestReason;
}

String _clock(DateTime moment) {
  final DateTime local = moment.toLocal();
  final String hours = local.hour.toString().padLeft(2, '0');
  final String minutes = local.minute.toString().padLeft(2, '0');
  return '$hours:$minutes';
}

ProviderLine _lastProblemLine(
  String problem,
  DateTime? at,
  DateTime now,
  ProviderLineTone tone,
) => ProviderLine(
  AppStrings.providersLastProblem(
    problem,
    at == null ? null : AppStrings.providerAgo(now.difference(at)),
  ),
  tone,
);

String _joined(String first, String second) => '$first · $second';

/// «Configured on the server» y el detalle del chip de Last.fm. Móvil: una
/// línea con tono por detalle. Escritorio: una sola línea con « · ».
List<ProviderLine> _configuredLines(
  ProviderChip chip,
  DateTime? limitedUntil,
  DateTime now,
  bool isDesktop,
) {
  final ProviderLine configured = ProviderLine(
    AppStrings.providersConfiguredOnServer,
  );
  // El disyuntor sigue abierto hasta que la sonda del servidor lo cierra
  // la hora puede ser ya pasada.
  final bool isStillLimited = limitedUntil != null && limitedUntil.isAfter(now);
  final (String, ProviderLineTone)? detail = switch (chip) {
    ProviderChip.authError => (
      AppStrings.providersAuthErrorDetail,
      ProviderLineTone.bad,
    ),
    ProviderChip.suspended => (
      AppStrings.providersSuspendedDetail,
      ProviderLineTone.bad,
    ),
    ProviderChip.rateLimited => (
      isStillLimited
          ? (isDesktop
                ? AppStrings.providersRateLimitedUntil(_clock(limitedUntil))
                : AppStrings.providersPausedUntil(_clock(limitedUntil)))
          : AppStrings.providersRetryingSoon,
      ProviderLineTone.warn,
    ),
    ProviderChip.proRequired => (
      AppStrings.providersProRequiredDetail,
      ProviderLineTone.warn,
    ),
    _ => null,
  };
  if (detail == null) {
    return <ProviderLine>[configured];
  }
  if (isDesktop) {
    return <ProviderLine>[ProviderLine(_joined(configured.text, detail.$1))];
  }
  return <ProviderLine>[configured, ProviderLine(detail.$1, detail.$2)];
}

/// Texto y tono de cada fila.
ProviderRowContent describeProvider(
  ProviderReport report,
  DateTime now, {
  bool isDesktop = false,
}) {
  final ProviderChip chip = providerChip(report);
  switch (report.kind) {
    case ProviderKind.youtubeMusic:
    case ProviderKind.spotifyImport:
      final bool isYoutube = report.kind == ProviderKind.youtubeMusic;
      final ProviderLastFailure? failure = report.lastFailure;
      final DateTime? brakeUntil = report.brakeUntil;
      return ProviderRowContent(
        chip: chip,
        cantTestReason: chip == ProviderChip.slowedDown
            ? (isDesktop
                  ? AppStrings.providersCantTestSlowedDesktop
                  : AppStrings.providersCantTestSlowed)
            : null,
        lines: <ProviderLine>[
          if (brakeUntil != null && isDesktop)
            ProviderLine(
              _joined(
                AppStrings.providersNoCredentials,
                AppStrings.providersResumeAround(_clock(brakeUntil)),
              ),
            )
          else if (brakeUntil != null)
            ProviderLine(
              AppStrings.providersResumeAround(_clock(brakeUntil)),
              ProviderLineTone.warn,
            )
          else
            ProviderLine(AppStrings.providersNoCredentials),
          if (failure == null)
            ProviderLine(AppStrings.providersNoProblems)
          else
            _lastProblemLine(
              isYoutube
                  ? AppStrings.providerFailureClass(failure.failureClass)
                  : AppStrings.providerSpotifyFailureClass(
                      failure.failureClass,
                    ),
              failure.at,
              now,
              switch (chip) {
                ProviderChip.requiresUpdate => ProviderLineTone.bad,
                ProviderChip.havingProblems => ProviderLineTone.warn,
                _ => ProviderLineTone.normal,
              },
            ),
          if (chip == ProviderChip.requiresUpdate)
            ProviderLine(
              isYoutube
                  ? AppStrings.providersUpdateYoutube
                  : AppStrings.providersUpdateSpotify,
            ),
        ],
      );
    case ProviderKind.listenbrainz:
      // Sale de `describeListenbrainz`: no hay un `ProviderReport` suyo.
      return ProviderRowContent(chip: chip, lines: const <ProviderLine>[]);
    case ProviderKind.lastfm:
      if (chip == ProviderChip.notConfigured) {
        return ProviderRowContent(
          chip: ProviderChip.notConfigured,
          cantTestReason: AppStrings.providersCantTestNotConfigured,
          lines: <ProviderLine>[
            ProviderLine(AppStrings.providersNotConfigured),
            ProviderLine(
              AppStrings.providersLastfmSetup,
              // En escritorio es una caja informativa, no una línea mono.
              isDesktop ? ProviderLineTone.info : ProviderLineTone.mono,
            ),
          ],
        );
      }
      final String? stopReason = report.stopReason;
      final DateTime? limitedUntil = report.rateLimitedUntil;
      final DateTime? proRequiredSince = report.proRequiredSince;
      return ProviderRowContent(
        chip: chip,
        cantTestReason: switch (chip) {
          ProviderChip.suspended => AppStrings.providersCantTestSuspended,
          ProviderChip.rateLimited => AppStrings.providersCantTestRateLimited,
          _ => null,
        },
        lines: <ProviderLine>[
          ..._configuredLines(chip, limitedUntil, now, isDesktop),
          // Con parada manda la parada: «el scrobbling sigue» sería falso.
          if (proRequiredSince != null && stopReason == null)
            ProviderLine(
              AppStrings.providersProRequiredBanner(proRequiredSince),
              ProviderLineTone.banner,
            ),
          if (stopReason != null)
            _lastProblemLine(
              AppStrings.lastfmStopProblem(stopReason),
              report.stoppedAt,
              now,
              ProviderLineTone.normal,
            )
          else if (limitedUntil != null)
            _lastProblemLine(
              AppStrings.lastfmRateLimitedProblem,
              null,
              now,
              ProviderLineTone.normal,
            )
          else
            ProviderLine(AppStrings.providersNoProblems),
          if (report.linksNeedingReconnect > 0)
            ProviderLine(
              AppStrings.providersReconnect(report.linksNeedingReconnect),
              ProviderLineTone.warn,
            ),
        ],
      );
  }
}

/// Fila de ListenBrainz: el token solo se dice si está; se pone en el servidor.
ProviderRowContent describeListenbrainz(
  ListenbrainzReport report, {
  bool isDesktop = false,
}) {
  final bool hasToken = report.isTokenConfigured;
  return ProviderRowContent(
    chip: listenbrainzChip(report),
    lines: <ProviderLine>[
      ProviderLine(
        AppStrings.providersListenbrainzToken(isConfigured: hasToken),
        hasToken ? ProviderLineTone.normal : ProviderLineTone.warn,
      ),
      if (!hasToken)
        ProviderLine(
          AppStrings.providersListenbrainzSetup,
          isDesktop ? ProviderLineTone.info : ProviderLineTone.mono,
        ),
    ],
  );
}

class _StampedList {
  const _StampedList(
    this.list, {
    required this.serverUrl,
    required this.userId,
  });

  final AdminProvidersApplied list;
  final String? serverUrl;
  final String? userId;

  bool isFor(String? currentServerUrl, String? currentUserId) =>
      serverUrl == currentServerUrl && userId == currentUserId;
}

class AdminProvidersView extends ConsumerStatefulWidget {
  const AdminProvidersView({super.key});

  @override
  ConsumerState<AdminProvidersView> createState() => _AdminProvidersViewState();
}

class _AdminProvidersViewState extends ConsumerState<AdminProvidersView>
    with WidgetsBindingObserver {
  Timer? _reread;

  /// Última lista que se pudo leer: una relectura fallida no la sustituye. Lleva
  /// el sello del servidor y la cuenta que la pidieron: con otra sesión no vale.
  _StampedList? _lastApplied;

  /// Con la pantalla tapada (otra pestaña del móvil) o la app en segundo
  /// plano no se pide nada: solo se relee mientras está visible.
  bool _isVisible = true;
  bool _isForeground = true;

  /// Lo pone el botón «Try again» de la lista fallida; se apaga al acabar la
  /// lectura.
  bool _isManualRetry = false;

  bool get _canReread => _isVisible && _isForeground;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _reread = Timer.periodic(providersRereadInterval, (_) {
      if (_canReread) {
        ref.invalidate(adminProvidersProvider);
      }
    });
    final bool isAlreadyRead = ref.exists(adminProvidersProvider);
    // `fireImmediately`: el hub o el perfil ya pueden tener el proveedor con
    // datos al entrar aquí, y sin esto la primera lectura no se guardaría.
    ref.listenManual(
      adminProvidersProvider,
      fireImmediately: true,
      _onProvidersChanged,
    );
    // El hub o el perfil mantienen vivo el proveedor (subtítulo de la fila) y
    // la vista reutilizaría su valor cacheado: al abrir se relee siempre
    // No se puede invalidar durante la construcción. Si nadie lo
    // tenía, la propia lectura de `build` ya es la nueva: no se duplica.
    if (isAlreadyRead) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _canReread) {
          ref.invalidate(adminProvidersProvider);
        }
      });
    }
  }

  /// Solo asigna campos: no reconstruye (`build` ya vigila el proveedor).
  void _onProvidersChanged(
    AsyncValue<AdminProvidersResult>? _,
    AsyncValue<AdminProvidersResult> next,
  ) {
    final AdminProvidersResult? value = next.value;
    if (value is AdminProvidersForbidden && !next.isLoading) {
      // Sin permiso la lista anterior ya no vale, por mucho que el sello
      // coincida.
      _lastApplied = null;
    }
    if (value is AdminProvidersApplied && !next.isLoading) {
      final SessionState session = ref.read(sessionControllerProvider);
      _lastApplied = _StampedList(
        value,
        serverUrl: session.server?.url,
        userId: session.user?.id,
      );
    }
    if (!next.isLoading) {
      _isManualRetry = false;
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final bool wasHidden = !_isVisible;
    // `indexedStack` mantiene montada la rama tapada con los tickers apagados.
    _isVisible = TickerMode.valuesOf(context).enabled;
    if (wasHidden && _canReread) {
      // No se puede invalidar durante la construcción.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _canReread) {
          ref.invalidate(adminProvidersProvider);
        }
      });
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final bool wasBackground = !_isForeground;
    // En escritorio perder el foco pasa a `inactive` y la ventana sigue a la
    // vista: solo ocultarla o enviarla al fondo para la relectura.
    _isForeground =
        state == AppLifecycleState.resumed ||
        state == AppLifecycleState.inactive;
    if (wasBackground && _canReread) {
      ref.invalidate(adminProvidersProvider);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _reread?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    // Mantiene vivo el controlador del Test mientras la pantalla esté montada:
    // si no, una lista que falla deja las filas sin oyente y se pierde la marca
    // y la cuenta atrás.
    ref.listen(providerTestControllerProvider, (_, _) {});
    final String? serverUrl = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.server?.url),
    );
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    final AsyncValue<AdminProvidersResult> async = ref.watch(
      adminProvidersProvider,
    );
    final AdminProvidersResult? fetched = async.value;
    final _StampedList? stamped = _lastApplied;
    // Mientras relee, `value` es lo anterior (quizá de otra sesión): solo vale
    // una lectura terminada o la guardada con el sello de la sesión actual.
    final AdminProvidersApplied? applied =
        fetched is AdminProvidersApplied && !async.isLoading
        ? fetched
        : (stamped != null && stamped.isFor(serverUrl, userId)
              ? stamped.list
              : null);
    final AdminProvidersResult? result =
        applied ?? (fetched is AdminProvidersApplied ? null : fetched);
    // El aviso se queda mientras el último resultado sea un fallo y haya lista:
    // una relectura periódica en vuelo no lo desmonta (ni lo vuelve a anunciar).
    final bool refreshFailed =
        applied != null &&
        fetched is AdminProvidersFailure &&
        !(async.isLoading && _isManualRetry);
    // Una relectura automática no tapa lo que ya se ve, ni siquiera el error
    // persistente; solo el reintento manual tras un fallo enseña la espera.
    final bool isWaiting =
        async.isLoading &&
        (result == null || (result is AdminProvidersFailure && _isManualRetry));

    final Widget body;
    if (isWaiting) {
      body = _Card(
        children: <Widget>[
          for (int i = 0; i < listedProviderCount; i++)
            const _SkeletonRow(),
        ],
      );
    } else if (result is AdminProvidersApplied) {
      final DateTime now = DateTime.now();
      body = _Card(
        children: <Widget>[
          for (final ProviderReport report in result.providers)
            _ProviderRow(
              kind: report.kind,
              content: describeProvider(report, now, isDesktop: isDesktop),
              isDesktop: isDesktop,
            ),
          if (result.listenbrainz != null)
            _ProviderRow(
              kind: ProviderKind.listenbrainz,
              content: describeListenbrainz(
                result.listenbrainz!,
                isDesktop: isDesktop,
              ),
              isDesktop: isDesktop,
            ),
        ],
      );
    } else if (result is AdminProvidersForbidden) {
      body = _Card(
        children: <Widget>[
          RestrictedState(
            shell: isDesktop ? MeloraShell.desktop : MeloraShell.mobile,
          ),
        ],
      );
    } else {
      void retry() {
        _isManualRetry = true;
        ref.invalidate(adminProvidersProvider);
      }

      body = isDesktop
          ? _DesktopFailedList(onRetry: retry)
          : _FailedList(onRetry: retry);
    }

    return SubPage(
      title: AppStrings.adminProvidersTitle,
      lead: isDesktop
          ? AppStrings.adminProvidersLeadDesktop
          : AppStrings.adminProvidersLead,
      isAdmin: true,
      desktopBreadcrumb: const ServerBreadcrumb(),
      children: <Widget>[
        if (refreshFailed)
          _RefreshFailedNotice(
            onRetry: () {
              _isManualRetry = true;
              ref.invalidate(adminProvidersProvider);
            },
          ),
        body,
        if (!isWaiting && result is AdminProvidersApplied && !isDesktop)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: _Hint(AppStrings.adminProvidersLastfmHint),
          ),
      ],
    );
  }
}

class _Card extends StatelessWidget {
  const _Card({required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        children: <Widget>[
          for (int i = 0; i < children.length; i++) ...<Widget>[
            // `.prov{border-bottom}`: el último no lleva separador.
            if (i > 0)
              Divider(
                height: 1,
                thickness: 1,
                color: AppColors.rowDivider,
              ),
            children[i],
          ],
        ],
      ),
    );
  }
}

class _Hint extends StatelessWidget {
  const _Hint(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text,
      style: AppTypography.caption.copyWith(color: AppColors.textMuted),
    );
  }
}

/// Aviso persistente sobre las filas cuando una relectura falla pero ya había
/// una lista que enseñar.
class _RefreshFailedNotice extends StatelessWidget {
  const _RefreshFailedNotice({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Semantics(
        liveRegion: true,
        child: Row(
          children: <Widget>[
            Icon(
              Icons.warning_amber_rounded,
              size: 16,
              color: AppColors.warningLight,
            ),
            const SizedBox(width: 8),
            Expanded(child: _Hint(AppStrings.providersRefreshFailed)),
            Semantics(
              button: true,
              label: AppStrings.providersTryAgain,
              excludeSemantics: true,
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: onRetry,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(minHeight: _retryTapHeight),
                  child: Align(
                    child: Text(
                      AppStrings.providersTryAgain,
                      style: AppTypography.chip.copyWith(
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                        color: AppColors.blueLight,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _FailedList extends StatelessWidget {
  const _FailedList({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return _Card(
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Row(
                children: <Widget>[
                  Icon(
                    Icons.warning_amber_rounded,
                    size: 16,
                    color: AppColors.warningLight,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      AppStrings.providersLoadFailed,
                      style: AppTypography.cardTitle.copyWith(
                        fontSize: 14,
                        color: AppColors.textSecondary,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              _Hint(AppStrings.providersLoadFailedHint),
              const SizedBox(height: 8),
              Semantics(
                button: true,
                label: AppStrings.providersTryAgain,
                excludeSemantics: true,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: onRetry,
                  // Área pulsable de 44 con la píldora azul de 04b dentro.
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minHeight: _retryTapHeight,
                    ),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: Container(
                        constraints: const BoxConstraints(minHeight: 32),
                        padding: const EdgeInsets.symmetric(horizontal: 12),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: AppColors.tint(AppColors.blue, 0.16),
                          borderRadius: BorderRadius.circular(99),
                        ),
                        child: Text(
                          AppStrings.providersTryAgain,
                          style: AppTypography.chip.copyWith(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                            color: AppColors.blueLight,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Bloque rojo persistente en una línea y «Try again» secundario.
class _DesktopFailedList extends StatelessWidget {
  const _DesktopFailedList({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return _Card(
      children: <Widget>[
        Container(
          constraints: const BoxConstraints(minHeight: 120),
          padding: const EdgeInsets.all(18),
          alignment: Alignment.center,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Semantics(
                liveRegion: true,
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 12,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.tint(AppColors.errorLight, 0.12),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: AppColors.tint(AppColors.errorLight, 0.35),
                    ),
                  ),
                  child: Text(
                    AppStrings.providersLoadFailedDesktop,
                    style: AppTypography.caption.copyWith(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                      color: AppColors.failedLight,
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Semantics(
                button: true,
                label: AppStrings.providersTryAgain,
                excludeSemantics: true,
                child: MouseRegion(
                  cursor: SystemMouseCursors.click,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: onRetry,
                    child: Container(
                      height: 36,
                      padding: const EdgeInsets.symmetric(horizontal: 22),
                      alignment: Alignment.center,
                      decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(
                          color: AppColors.tint(AppColors.textPrimary, 0.12),
                        ),
                      ),
                      child: Text(
                        AppStrings.providersTryAgain,
                        style: AppTypography.chip.copyWith(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.textSecondary,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _SkeletonBar extends StatelessWidget {
  const _SkeletonBar({this.width, this.height = 14, this.radius = 6});

  final double? width;
  final double height;
  final double radius;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        color: AppColors.progressTrack,
        borderRadius: BorderRadius.circular(radius),
      ),
    );
  }
}

class _SkeletonRow extends StatelessWidget {
  const _SkeletonRow();

  @override
  Widget build(BuildContext context) {
    return const Padding(
      padding: EdgeInsets.all(15),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              _SkeletonBar(width: 36, height: 36, radius: 11),
              SizedBox(width: 12),
              Expanded(child: _SkeletonBar()),
              SizedBox(width: 12),
              _SkeletonBar(width: 62, height: 22, radius: 99),
            ],
          ),
          SizedBox(height: 9),
          Padding(
            padding: EdgeInsets.only(left: _mobileLineIndent),
            child: _SkeletonBar(width: 120, height: 11),
          ),
        ],
      ),
    );
  }
}

String _initials(ProviderKind kind, bool isDesktop) => switch (kind) {
  ProviderKind.youtubeMusic => isDesktop ? 'YT' : '▶',
  ProviderKind.spotifyImport => isDesktop ? 'SP' : '♫',
  ProviderKind.lastfm => isDesktop ? 'FM' : 'fm',
  ProviderKind.listenbrainz => isDesktop ? 'LB' : 'lb',
};

String _name(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'YouTube Music',
  ProviderKind.spotifyImport => AppStrings.providersSpotifyImportName,
  ProviderKind.lastfm => 'Last.fm',
  ProviderKind.listenbrainz => 'ListenBrainz',
};

String _gradientKey(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'zep',
  ProviderKind.spotifyImport => 'night',
  ProviderKind.lastfm => 'thunder',
  ProviderKind.listenbrainz => 'night',
};

Color _chipColor(ProviderChip chip) => switch (chip) {
  ProviderChip.working || ProviderChip.configured => AppColors.success,
  ProviderChip.noData => AppColors.textSecondary,
  ProviderChip.requiresUpdate ||
  ProviderChip.authError ||
  ProviderChip.suspended => AppColors.errorLight,
  ProviderChip.slowedDown ||
  ProviderChip.havingProblems ||
  ProviderChip.rateLimited ||
  ProviderChip.proRequired => AppColors.warningLight,
  ProviderChip.notConfigured => AppColors.textSecondary,
};

Color _lineColor(ProviderLineTone tone) => switch (tone) {
  ProviderLineTone.normal => AppColors.textMuted,
  ProviderLineTone.warn => AppColors.warningLight,
  ProviderLineTone.bad => AppColors.errorLight,
  ProviderLineTone.mono || ProviderLineTone.neutral => AppColors.textSecondary,
  ProviderLineTone.ok => AppColors.success,
  ProviderLineTone.info => AppColors.blueLight,
  ProviderLineTone.banner => AppColors.warningLight,
};

/// Glifo del chip en escritorio; en móvil el chip va sin glifo.
String _chipGlyph(ProviderChip chip) => switch (chip) {
  ProviderChip.working || ProviderChip.configured => '✓',
  ProviderChip.slowedDown || ProviderChip.rateLimited => '⏸',
  ProviderChip.requiresUpdate || ProviderChip.authError => '✕',
  ProviderChip.havingProblems || ProviderChip.proRequired => '⚠',
  ProviderChip.notConfigured || ProviderChip.noData => '–',
  ProviderChip.suspended => '⛔',
};

/// Nombre corto del proveedor dentro de una frase de resultado.
String _shortName(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'YouTube',
  ProviderKind.spotifyImport => 'Spotify',
  ProviderKind.lastfm => 'Last.fm',
  ProviderKind.listenbrainz => 'ListenBrainz',
};

/// La línea de resultado de un Test, con su tono. `null` si no hay ninguna.
ProviderLine? _testResultLine(
  ProviderKind kind,
  ProviderTestOutcome? outcome,
  bool isDesktop,
) {
  final String name = _shortName(kind);
  return switch (outcome) {
    ProviderTestDone(verdict: ProviderTestVerdict.ok, :final int? latencyMs) =>
      ProviderLine(
        AppStrings.providersTestWorking(latencyMs),
        ProviderLineTone.ok,
      ),
    ProviderTestDone(
      verdict: ProviderTestVerdict.failed,
      :final String? reason,
    ) =>
      ProviderLine(
        AppStrings.providersTestFailed(
          AppStrings.providerTestFailedReason(reason, name),
        ),
        ProviderLineTone.bad,
      ),
    ProviderTestDone(
      verdict: ProviderTestVerdict.notRun,
      :final String? reason,
    ) =>
      ProviderLine(
        AppStrings.providersTestNotRun(
          AppStrings.providerTestNotRunReason(reason, name),
        ),
        ProviderLineTone.neutral,
      ),
    ProviderTestUnreachable() => ProviderLine(
      AppStrings.providersTestUnreachable(isDesktop: isDesktop),
      ProviderLineTone.bad,
    ),
    ProviderTestForbidden() => ProviderLine(
      AppStrings.providersTestForbidden(isDesktop: isDesktop),
      ProviderLineTone.bad,
    ),
    _ => null,
  };
}

class _ProviderRow extends ConsumerWidget {
  const _ProviderRow({
    required this.kind,
    required this.content,
    required this.isDesktop,
  });

  final ProviderKind kind;
  final ProviderRowContent content;
  final bool isDesktop;

  Future<void> _runTest(BuildContext context, WidgetRef ref) async {
    // Antes del `await`: el contexto puede no estar montado cuando conteste.
    final FlutterView view = View.of(context);
    final TextDirection textDirection = Directionality.of(context);
    final ProviderTestOutcome? outcome = await ref
        .read(providerTestControllerProvider.notifier)
        .run(kind);
    // Si el usuario ya salió de la pantalla, no se anuncia nada.
    if (outcome == null || !context.mounted) {
      return;
    }
    final String result = switch (outcome) {
      ProviderTestCoolingDown(:final int retryAfterSeconds) =>
        isDesktop
            ? AppStrings.providersTestAgainDesktop(retryAfterSeconds)
            : AppStrings.providersTestAgainMobile(retryAfterSeconds),
      _ => _withoutGlyph(_testResultLine(kind, outcome, isDesktop)?.text ?? ''),
    };
    unawaited(
      SemanticsService.sendAnnouncement(
        view,
        '${_name(kind)}: $result',
        textDirection,
      ),
    );
  }

  /// El lector pronunciaría «✓», «✕», «–» o «⚠»; solo se quitan del anuncio.
  static String _withoutGlyph(String text) =>
      text.replaceFirst(RegExp(r'^[✓✕–⚠]\s*'), '');

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ProviderTestEntry entry =
        ref.watch(providerTestControllerProvider)[kind] ??
        const ProviderTestEntry();
    final bool canRun = ref.watch(
      sessionControllerProvider.select(
        (SessionState s) =>
            s.permissions.contains(Permission.serverMaintenanceRun),
      ),
    );
    final ProviderLine? resultLine = _testResultLine(
      kind,
      entry.outcome,
      isDesktop,
    );
    final DateTime? checkedAt = entry.lastCheckedAt;
    final String? lastChecked = checkedAt == null
        ? null
        : AppStrings.providersLastChecked(
            AppStrings.providerAgo(DateTime.now().difference(checkedAt)),
          );
    final ProviderRowContent shown = ProviderRowContent(
      chip: content.chip,
      cantTestReason: content.cantTestReason,
      lines: <ProviderLine>[
        ...content.lines,
        // Labs es lento: mientras espera se dice que es normal.
        if (entry.isTesting && kind == ProviderKind.listenbrainz)
          ProviderLine(AppStrings.providersListenbrainzSlowTest),
        ?resultLine,
        if (isDesktop && lastChecked != null)
          ProviderLine(
            entry.isCoolingDown
                ? '$lastChecked · ${AppStrings.providersTestOncePerMinute}'
                : lastChecked,
          ),
        // En escritorio el motivo va en la columna de texto, antes del
        // chip; en móvil, junto al botón.
        if (isDesktop && content.cantTestReason != null)
          ProviderLine(content.cantTestReason!),
      ],
    );
    final String buttonLabel = entry.isTesting
        ? AppStrings.providersTesting
        : entry.isCoolingDown
        ? (isDesktop
              ? AppStrings.providersTestAgainDesktop(entry.cooldownSeconds)
              : AppStrings.providersTestAgainMobile(entry.cooldownSeconds))
        : AppStrings.providersTest;
    final bool isEnabled =
        canRun &&
        content.cantTestReason == null &&
        !entry.isTesting &&
        !entry.isCoolingDown;
    final Widget testButton = _TestButton(
      label: buttonLabel,
      hint: isDesktop ? null : content.cantTestReason ?? lastChecked,
      fillsRow: !isDesktop,
      isBusy: entry.isTesting,
      onTap: isEnabled ? () => _runTest(context, ref) : null,
    );
    final Widget row = _rowBody(shown, testButton);
    final (Color, Color?)? accent = isDesktop
        ? _desktopAccent(entry)
        : _mobileAccent(entry.outcome);
    if (accent == null) {
      return row;
    }
    return DecoratedBox(
      decoration: BoxDecoration(
        color: accent.$2,
        border: Border(left: BorderSide(color: accent.$1, width: 3)),
      ),
      child: row,
    );
  }

  /// Móvil (05a-05e): verde, rojo o gris según el resultado; nada al probar.
  (Color, Color?)? _mobileAccent(ProviderTestOutcome? outcome) {
    final Color? bar = switch (outcome) {
      ProviderTestDone(verdict: ProviderTestVerdict.ok) => AppColors.success,
      ProviderTestDone(verdict: ProviderTestVerdict.failed) ||
      ProviderTestUnreachable() ||
      ProviderTestForbidden() => AppColors.errorLight,
      ProviderTestDone() => AppColors.textSecondary,
      _ => null,
    };
    return bar == null ? null : (bar, bar.withValues(alpha: 0.06));
  }

  /// Escritorio: azul al probar y con Working / Not
  /// run; con Failed o error de red, solo la barra roja, sin tinte.
  (Color, Color?)? _desktopAccent(ProviderTestEntry entry) {
    final (Color, Color?) live = (
      AppColors.blue,
      AppColors.tint(AppColors.blue, 0.1),
    );
    if (entry.isTesting) {
      return live;
    }
    return switch (entry.outcome) {
      ProviderTestDone(verdict: ProviderTestVerdict.failed) ||
      ProviderTestUnreachable() ||
      ProviderTestForbidden() => (AppColors.deleteBullet, null),
      // En cuenta atrás la fila ya va sin acento; y con el resultado de
      // hace más de un minuto («just now» ya no aplica), tampoco.
      ProviderTestDone() => _isFresh(entry) ? live : null,
      _ => null,
    };
  }

  bool _isFresh(ProviderTestEntry entry) {
    final DateTime? checkedAt = entry.lastCheckedAt;
    return !entry.isCoolingDown &&
        checkedAt != null &&
        DateTime.now().difference(checkedAt) < _liveAccentDuration;
  }

  Widget _rowBody(ProviderRowContent content, Widget testButton) {
    final Widget icon = Container(
      width: 36,
      height: 36,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(11),
        gradient: AppGradients.cover(_gradientKey(kind)),
      ),
      child: Text(
        _initials(kind, isDesktop),
        style: AppTypography.chip.copyWith(
          fontSize: 12,
          fontWeight: FontWeight.w800,
          color: AppColors.onAccent,
        ),
      ),
    );
    final Widget chip = _StatusChip(chip: content.chip, isDesktop: isDesktop);
    final Widget lines = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        for (final ProviderLine line in content.lines)
          if (line.tone == ProviderLineTone.info)
            _InfoNote(line.text)
          else if (line.tone == ProviderLineTone.banner)
            Padding(
              padding: const EdgeInsets.only(top: 8, bottom: 4),
              child: AdminFlowBanner(
                line.text,
                radius: isDesktop ? 12 : 14,
                isWarning: true,
                key: const ValueKey<String>('pro-required-banner'),
              ),
            )
          else
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                line.text,
                style: AppTypography.caption.copyWith(
                  fontSize: line.tone == ProviderLineTone.mono ? 11 : 12,
                  fontFamily: line.tone == ProviderLineTone.mono
                      ? 'monospace'
                      : null,
                  color: _lineColor(line.tone),
                ),
              ),
            ),
      ],
    );
    final Text title = Text(
      _name(kind),
      style: AppTypography.cardTitle.copyWith(fontSize: 14),
    );

    return Padding(
      padding: const EdgeInsets.all(15),
      child: isDesktop
          ? Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                icon,
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[title, lines],
                  ),
                ),
                const SizedBox(width: 12),
                chip,
                const SizedBox(width: 12),
                testButton,
              ],
            )
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Row(
                  children: <Widget>[
                    icon,
                    const SizedBox(width: 12),
                    Expanded(child: title),
                    const SizedBox(width: 12),
                    chip,
                  ],
                ),
                Padding(
                  padding: const EdgeInsets.only(left: _mobileLineIndent),
                  child: lines,
                ),
                const SizedBox(height: 9),
                Padding(
                  padding: const EdgeInsets.only(left: _mobileLineIndent),
                  child: testButton,
                ),
              ],
            ),
    );
  }
}

/// Caja informativa con la instrucción de Last.fm sin configurar.
class _InfoNote extends StatelessWidget {
  const _InfoNote(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 4),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: AppColors.tint(AppColors.blue, 0.1),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.tint(AppColors.blue, 0.3)),
      ),
      child: Text(
        text,
        style: AppTypography.caption.copyWith(
          fontSize: 12.5,
          color: AppColors.blueLight,
        ),
      ),
    );
  }
}

class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.chip, required this.isDesktop});

  final ProviderChip chip;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final Color color = _chipColor(chip);
    final String label = AppStrings.providerChipLabel(chip);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        isDesktop ? '${_chipGlyph(chip)} $label' : label,
        style: AppTypography.chip.copyWith(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}

/// Diámetro del indicador de «Testing…» (marco 05).
const double _testSpinnerSize = 11;

/// «Test» con su texto de al lado. `onTap == null` lo deja desactivado (sin
/// permiso, con motivo, probando o en cuenta atrás). Mientras prueba
/// se pinta en azul con un indicador que se para con movimiento reducido.
class _TestButton extends StatelessWidget {
  const _TestButton({
    required this.label,
    required this.hint,
    required this.fillsRow,
    required this.isBusy,
    required this.onTap,
  });

  final String label;
  final String? hint;

  /// Móvil (`.pa .hint{flex:1}`): el texto ocupa el resto y la píldora va al
  /// borde derecho, haya texto o no.
  final bool fillsRow;
  final bool isBusy;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final Color textColor = isBusy
        ? AppColors.blueLight
        : AppColors.textSecondary;
    final Widget pill = Container(
      constraints: const BoxConstraints(minHeight: 32),
      padding: const EdgeInsets.symmetric(horizontal: 12),
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: isBusy
            ? AppColors.blue.withValues(alpha: 0.16)
            : AppColors.progressTrack,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (isBusy) ...<Widget>[
            SizedBox(
              width: _testSpinnerSize,
              height: _testSpinnerSize,
              child: reduceMotion
                  ? DecoratedBox(
                      key: const ValueKey<String>(
                        'provider-test-spinner-still',
                      ),
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: AppColors.blueLight,
                          width: 2,
                        ),
                      ),
                    )
                  : CircularProgressIndicator(
                      strokeWidth: 2,
                      color: AppColors.blueLight,
                    ),
            ),
            const SizedBox(width: 7),
          ],
          Text(
            label,
            style: AppTypography.chip.copyWith(
              fontSize: 11.5,
              fontWeight: FontWeight.w700,
              color: textColor,
            ),
          ),
        ],
      ),
    );
    final VoidCallback? tap = onTap;
    return Row(
      mainAxisSize: fillsRow ? MainAxisSize.max : MainAxisSize.min,
      children: <Widget>[
        if (fillsRow) ...<Widget>[
          Expanded(
            child: hint == null ? const SizedBox.shrink() : _Hint(hint!),
          ),
          const SizedBox(width: 10),
        ],
        Semantics(
          button: true,
          enabled: tap != null,
          // El motivo o «Last checked» ya se lee como su propio `_Hint`.
          label: label,
          excludeSemantics: true,
          child: tap == null
              ? Opacity(opacity: isBusy ? 1 : 0.45, child: pill)
              : GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: tap,
                  child: pill,
                ),
        ),
      ],
    );
  }
}
