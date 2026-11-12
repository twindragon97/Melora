/// Pantalla «Providers» de administración (M24b C3, marcos 04 y D04).
///
/// Tres filas fijas (YouTube Music, Spotify import, Last.fm) con el estado real
/// de `GET /admin/providers`, sin prioridad, interruptor ni «Add source». El
/// botón «Test» se pinta desactivado: su acción es la pieza C4. Cuando probar
/// no se puede (freno, Last.fm sin configurar, suspendido o con límite), la
/// fila dice el motivo.
///
/// Se relee cada 30 s mientras la pantalla está montada (D-359.4); la espera
/// se pinta como esqueleto y un fallo deja un mensaje persistente con «Try
/// again».
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_providers_repository.dart';
import '../../state/admin_providers_provider.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_server_hub.dart' show ServerBreadcrumb;

/// Cada cuánto se relee el estado mientras la pantalla está visible.
const Duration providersRereadInterval = Duration(seconds: 30);

/// Altura mínima del área pulsable de «Try again».
const double _retryTapHeight = 44;

/// Sangría de las líneas bajo el título en móvil (icono 36 + hueco 12).
const double _mobileLineIndent = 48;

enum ProviderLineTone { normal, warn, bad, mono }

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

/// Texto y tono de cada fila según el §3.4 y los marcos 04c-04k.
ProviderRowContent describeProvider(ProviderReport report, DateTime now) {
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
            ? AppStrings.providersCantTestSlowed
            : null,
        lines: <ProviderLine>[
          if (brakeUntil != null)
            ProviderLine(
              AppStrings.providersResumeAround(_clock(brakeUntil)),
              ProviderLineTone.warn,
            )
          else
            const ProviderLine(AppStrings.providersNoCredentials),
          if (failure == null)
            const ProviderLine(AppStrings.providersNoProblems)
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
    case ProviderKind.lastfm:
      if (chip == ProviderChip.notConfigured) {
        return const ProviderRowContent(
          chip: ProviderChip.notConfigured,
          cantTestReason: AppStrings.providersCantTestNotConfigured,
          lines: <ProviderLine>[
            ProviderLine(AppStrings.providersNotConfigured),
            ProviderLine(
              AppStrings.providersLastfmSetup,
              ProviderLineTone.mono,
            ),
          ],
        );
      }
      final String? stopReason = report.stopReason;
      final DateTime? limitedUntil = report.rateLimitedUntil;
      return ProviderRowContent(
        chip: chip,
        cantTestReason: switch (chip) {
          ProviderChip.suspended => AppStrings.providersCantTestSuspended,
          ProviderChip.rateLimited => AppStrings.providersCantTestRateLimited,
          _ => null,
        },
        lines: <ProviderLine>[
          const ProviderLine(AppStrings.providersConfiguredOnServer),
          if (chip == ProviderChip.authError)
            const ProviderLine(
              AppStrings.providersAuthErrorDetail,
              ProviderLineTone.bad,
            ),
          if (chip == ProviderChip.suspended)
            const ProviderLine(
              AppStrings.providersSuspendedDetail,
              ProviderLineTone.bad,
            ),
          if (chip == ProviderChip.rateLimited)
            ProviderLine(
              // El disyuntor sigue abierto hasta que la sonda del servidor lo
              // cierra (DM-6): la hora puede ser ya pasada.
              limitedUntil!.isAfter(now)
                  ? AppStrings.providersPausedUntil(_clock(limitedUntil))
                  : AppStrings.providersRetryingSoon,
              ProviderLineTone.warn,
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
            const ProviderLine(AppStrings.providersNoProblems),
          if (report.linksNeedingReconnect > 0)
            ProviderLine(
              AppStrings.providersReconnect(report.linksNeedingReconnect),
              ProviderLineTone.warn,
            ),
        ],
      );
  }
}

class AdminProvidersView extends ConsumerStatefulWidget {
  const AdminProvidersView({super.key});

  @override
  ConsumerState<AdminProvidersView> createState() => _AdminProvidersViewState();
}

class _AdminProvidersViewState extends ConsumerState<AdminProvidersView> {
  Timer? _reread;

  @override
  void initState() {
    super.initState();
    _reread = Timer.periodic(
      providersRereadInterval,
      (_) => ref.invalidate(adminProvidersProvider),
    );
  }

  @override
  void dispose() {
    _reread?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final AsyncValue<AdminProvidersResult> async = ref.watch(
      adminProvidersProvider,
    );
    final AdminProvidersResult? result = async.value;
    // Una relectura periódica no tapa lo que ya se ve; un reintento tras un
    // fallo sí enseña la espera, para que no se parezca a seguir fallando.
    final bool isWaiting =
        async.isLoading && (result == null || result is AdminProvidersFailure);

    final Widget body;
    if (isWaiting) {
      body = _Card(
        children: <Widget>[
          for (int i = 0; i < ProviderKind.values.length; i++)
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
              content: describeProvider(report, now),
              isDesktop: isDesktop,
            ),
        ],
      );
    } else {
      body = _FailedList(onRetry: () => ref.invalidate(adminProvidersProvider));
    }

    return SubPage(
      title: AppStrings.adminProvidersTitle,
      lead: isDesktop
          ? AppStrings.adminProvidersLeadDesktop
          : AppStrings.adminProvidersLead,
      isAdmin: true,
      desktopBreadcrumb: const ServerBreadcrumb(),
      children: <Widget>[
        body,
        if (!isWaiting && result is AdminProvidersApplied && !isDesktop)
          const Padding(
            padding: EdgeInsets.only(top: 12),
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
      child: Column(children: children),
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
                  const Icon(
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
              const _Hint(AppStrings.providersLoadFailedHint),
              Semantics(
                button: true,
                label: AppStrings.providersTryAgain,
                excludeSemantics: true,
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: onRetry,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minHeight: _retryTapHeight,
                    ),
                    child: Align(
                      alignment: Alignment.centerLeft,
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
};

String _name(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'YouTube Music',
  ProviderKind.spotifyImport => 'Spotify import',
  ProviderKind.lastfm => 'Last.fm',
};

String _gradientKey(ProviderKind kind) => switch (kind) {
  ProviderKind.youtubeMusic => 'zep',
  ProviderKind.spotifyImport => 'night',
  ProviderKind.lastfm => 'thunder',
};

Color _chipColor(ProviderChip chip) => switch (chip) {
  ProviderChip.working || ProviderChip.configured => AppColors.success,
  ProviderChip.requiresUpdate ||
  ProviderChip.authError ||
  ProviderChip.suspended => AppColors.errorLight,
  ProviderChip.slowedDown ||
  ProviderChip.havingProblems ||
  ProviderChip.rateLimited => AppColors.warningLight,
  ProviderChip.notConfigured => AppColors.textSecondary,
};

Color _lineColor(ProviderLineTone tone) => switch (tone) {
  ProviderLineTone.normal => AppColors.textMuted,
  ProviderLineTone.warn => AppColors.warningLight,
  ProviderLineTone.bad => AppColors.errorLight,
  ProviderLineTone.mono => AppColors.textSecondary,
};

class _ProviderRow extends StatelessWidget {
  const _ProviderRow({
    required this.kind,
    required this.content,
    required this.isDesktop,
  });

  final ProviderKind kind;
  final ProviderRowContent content;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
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
          color: AppColors.textPrimary,
        ),
      ),
    );
    final Widget chip = _StatusChip(chip: content.chip, isDesktop: isDesktop);
    final Widget lines = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        for (final ProviderLine line in content.lines)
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
    final Widget testButton = _TestButton(reason: content.cantTestReason);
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

class _StatusChip extends StatelessWidget {
  const _StatusChip({required this.chip, required this.isDesktop});

  final ProviderChip chip;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final Color color = _chipColor(chip);
    final String label = AppStrings.providerChipLabel(chip.name);
    final bool isOk =
        chip == ProviderChip.working || chip == ProviderChip.configured;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        isDesktop && isOk ? '✓ $label' : label,
        style: AppTypography.chip.copyWith(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}

/// «Test» sin acción hasta C4, siempre desactivado; con el motivo al lado
/// cuando probar no tiene sentido (D-360.2).
class _TestButton extends StatelessWidget {
  const _TestButton({required this.reason});

  final String? reason;

  @override
  Widget build(BuildContext context) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (reason != null)
          Flexible(child: _Hint(reason!))
        else
          const SizedBox.shrink(),
        const SizedBox(width: 10),
        Semantics(
          button: true,
          enabled: false,
          label: reason == null
              ? AppStrings.providersTest
              : '${AppStrings.providersTest}, $reason',
          excludeSemantics: true,
          child: Opacity(
            opacity: 0.45,
            child: Container(
              constraints: const BoxConstraints(minHeight: 32),
              padding: const EdgeInsets.symmetric(horizontal: 12),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: AppColors.progressTrack,
                borderRadius: BorderRadius.circular(99),
              ),
              child: Text(
                AppStrings.providersTest,
                style: AppTypography.chip.copyWith(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}
