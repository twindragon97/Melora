/// Pantalla «Storage» de administración (M24b C2, marcos 03 y D03).
///
/// Tres bloques independientes: Disk (`/admin/status/storage`), Library
/// (`/server/stats`) y Last.fm cache (`/admin/status/lastfm-cache`). Cada uno
/// tiene su provider y su estado de error, así que si uno falla los otros se
/// pintan (03b). No hay desglose del disco (D-358.2) ni cifras de mock.
///
/// Mientras un bloque espera dice «Measuring…», que no se parece a un fallo ni
/// a un valor; un fallo deja una marca persistente con «Try again» en el propio
/// bloque, que vuelve a pedir solo ese bloque.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/lastfm_cache_repository.dart';
import '../../data/api/server_stats_repository.dart';
import '../../data/api/server_storage_repository.dart';
import '../../state/server_stats_provider.dart';
import '../../state/server_storage_providers.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'admin_backup_block.dart';
import 'admin_server_hub.dart' show ServerBreadcrumb;

/// Altura mínima del área pulsable de «Try again».
const double _retryTapHeight = 44;

class AdminStorageView extends ConsumerWidget {
  const AdminStorageView({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    const Widget disk = _Group(
      label: AppStrings.storageDiskLabel,
      child: _DiskBlock(),
    );
    const Widget library = _Group(
      label: AppStrings.storageLibraryLabel,
      child: _LibraryBlock(),
    );
    final Widget cache = _Group(
      label: AppStrings.storageLastfmLabel,
      child: _CacheBlock(isDesktop: isDesktop),
    );

    return SubPage(
      title: AppStrings.adminStorageTitle,
      lead: AppStrings.adminStorageLead,
      isAdmin: true,
      desktopBreadcrumb: const ServerBreadcrumb(),
      children: <Widget>[
        if (isDesktop)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              const Expanded(
                child: Column(
                  children: <Widget>[disk, SizedBox(height: 12), library],
                ),
              ),
              const SizedBox(width: 20),
              Expanded(
                child: Column(
                  children: <Widget>[
                    cache,
                    const AdminBackupBlock(isDesktop: true),
                  ],
                ),
              ),
            ],
          )
        else ...<Widget>[
          disk,
          library,
          cache,
          const AdminBackupBlock(isDesktop: false),
        ],
      ],
    );
  }
}

class _Group extends StatelessWidget {
  const _Group({required this.label, required this.child});

  final String label;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Semantics(
          header: true,
          child: Text(
            label.toUpperCase(),
            style: AppTypography.fieldLabel.copyWith(
              fontSize: 10.5,
              letterSpacing: 1.2,
              color: AppColors.textMuted,
            ),
          ),
        ),
        const SizedBox(height: 8),
        child,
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
      padding: const EdgeInsets.all(16),
      margin: const EdgeInsets.only(bottom: 4),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: children,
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

/// «820 GB free» y, a su derecha, «of 2 TB».
class _Headline extends StatelessWidget {
  const _Headline({required this.value, required this.suffix});

  final String value;
  final String suffix;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.baseline,
      textBaseline: TextBaseline.alphabetic,
      children: <Widget>[
        Text(value, style: AppTypography.cardTitle.copyWith(fontSize: 17)),
        const SizedBox(width: 6),
        Text(
          suffix,
          style: AppTypography.chip.copyWith(
            fontSize: 12,
            color: AppColors.textMuted,
          ),
        ),
      ],
    );
  }
}

/// Barra de uso; [markerFraction] pinta la marca del umbral de limpieza.
class _UsageBar extends StatelessWidget {
  const _UsageBar({
    required this.fraction,
    this.markerFraction,
    this.thin = false,
  });

  final double fraction;
  final double? markerFraction;
  final bool thin;

  @override
  Widget build(BuildContext context) {
    final double height = thin ? 5 : 8;
    final double clamped = fraction.clamp(0.0, 1.0);
    return ExcludeSemantics(
      child: LayoutBuilder(
        builder: (BuildContext context, BoxConstraints constraints) {
          final double width = constraints.maxWidth;
          return SizedBox(
            height: height,
            child: Stack(
              clipBehavior: Clip.none,
              children: <Widget>[
                Positioned.fill(
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: AppColors.progressTrack,
                      borderRadius: BorderRadius.circular(5),
                    ),
                  ),
                ),
                Positioned(
                  left: 0,
                  top: 0,
                  bottom: 0,
                  width: width * clamped,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: AppColors.blue,
                      borderRadius: BorderRadius.circular(5),
                    ),
                  ),
                ),
                if (markerFraction != null)
                  Positioned(
                    left: width * markerFraction!.clamp(0.0, 1.0),
                    top: -3,
                    bottom: -3,
                    width: 2,
                    child: const ColoredBox(color: AppColors.warningLight),
                  ),
              ],
            ),
          );
        },
      ),
    );
  }
}

/// Fallo persistente del bloque, con su reintento. No desaparece solo.
class _FailedBlock extends StatelessWidget {
  const _FailedBlock({required this.message, required this.onRetry});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return _Card(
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
                message,
                style: AppTypography.cardTitle.copyWith(
                  fontSize: 14,
                  color: AppColors.textSecondary,
                ),
              ),
            ),
          ],
        ),
        Semantics(
          button: true,
          label: AppStrings.storageTryAgain,
          excludeSemantics: true,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: onRetry,
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: _retryTapHeight),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  AppStrings.storageTryAgain,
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
    );
  }
}

class _MeasuringBlock extends StatelessWidget {
  const _MeasuringBlock();

  @override
  Widget build(BuildContext context) {
    return const _Card(children: <Widget>[_Hint(AppStrings.storageMeasuring)]);
  }
}

class _DiskBlock extends ConsumerWidget {
  const _DiskBlock();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<ServerStorageReading?> disk = ref.watch(
      serverDiskProvider,
    );
    if (disk.isLoading) {
      return const _MeasuringBlock();
    }
    final ServerStorageReading? reading = disk.value;
    if (reading == null) {
      return _FailedBlock(
        message: AppStrings.storageDiskFailed,
        onRetry: () => ref.invalidate(serverDiskProvider),
      );
    }
    final int? total = reading.totalBytes;
    final String free = AppStrings.storageDiskFree(reading.freeBytes);
    final String of = total == null ? '' : AppStrings.storageDiskOf(total);
    return _Card(
      children: <Widget>[
        Semantics(
          container: true,
          label: '$free $of'.trim(),
          child: ExcludeSemantics(
            child: _Headline(value: free, suffix: of),
          ),
        ),
        if (total != null) ...<Widget>[
          const SizedBox(height: 10),
          _UsageBar(fraction: (total - reading.freeBytes) / total),
        ],
        const SizedBox(height: 8),
        const _Hint(AppStrings.storageDiskHint),
      ],
    );
  }
}

class _LibraryBlock extends ConsumerWidget {
  const _LibraryBlock();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<ServerStatsResult> stats = ref.watch(serverStatsProvider);
    if (stats.isLoading) {
      return const _MeasuringBlock();
    }
    final ServerStatsResult? result = stats.value;
    if (result is! ServerStatsApplied) {
      return _FailedBlock(
        message: AppStrings.storageLibraryFailed,
        onRetry: () => ref.invalidate(serverStatsProvider),
      );
    }
    return _Card(
      children: <Widget>[
        _CountRow(
          label: AppStrings.adminStorageTracks,
          value: AppStrings.compactCount(result.stats.trackCount),
        ),
        const SizedBox(height: 10),
        _CountRow(
          label: AppStrings.adminStorageAlbums,
          value: AppStrings.compactCount(result.stats.albumCount),
        ),
      ],
    );
  }
}

class _CountRow extends StatelessWidget {
  const _CountRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      container: true,
      label: '$label $value',
      child: ExcludeSemantics(
        child: Row(
          children: <Widget>[
            Expanded(
              child: Text(
                label,
                style: AppTypography.cardTitle.copyWith(fontSize: 14),
              ),
            ),
            Text(
              value,
              style: AppTypography.cardTitle.copyWith(
                fontSize: 14,
                color: AppColors.blueLight,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _CacheBlock extends ConsumerWidget {
  const _CacheBlock({required this.isDesktop});

  final bool isDesktop;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<LastfmCacheResult> cache = ref.watch(lastfmCacheProvider);
    if (cache.isLoading) {
      return const _MeasuringBlock();
    }
    final LastfmCacheResult? result = cache.value;
    return switch (result) {
      LastfmCacheApplied(:final LastfmCacheUsage usage) =>
        usage.measuredAt == null
            ? const _Card(
                children: <Widget>[
                  Text(
                    AppStrings.storageCacheNotMeasured,
                    style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                      color: AppColors.textSecondary,
                    ),
                  ),
                  SizedBox(height: 6),
                  _Hint(AppStrings.storageCacheNotMeasuredHint),
                ],
              )
            : _CacheUsageCard(usage: usage, isDesktop: isDesktop),
      LastfmCacheNotConfigured() => const _Card(
        children: <Widget>[
          Text(
            AppStrings.storageCacheNotConfigured,
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: AppColors.textSecondary,
            ),
          ),
          SizedBox(height: 6),
          _Hint(AppStrings.storageCacheNotConfiguredHint),
        ],
      ),
      _ => _FailedBlock(
        message: AppStrings.storageCacheFailed,
        onRetry: () => ref.invalidate(lastfmCacheProvider),
      ),
    };
  }
}

class _CacheUsageCard extends StatelessWidget {
  const _CacheUsageCard({required this.usage, required this.isDesktop});

  final LastfmCacheUsage usage;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final String ago = AppStrings.storageMeasuredAgo(
      DateTime.now().difference(usage.measuredAt!),
    );
    final String cleanup = AppStrings.storageCacheCleanup(
      usage.evictionThresholdBytes,
    );
    return _Card(
      children: <Widget>[
        Semantics(
          container: true,
          label:
              '${AppStrings.storageCacheBytes(usage.totalBytes)} '
              '${AppStrings.storageCacheLimit(usage.quotaBytes)}',
          child: ExcludeSemantics(
            child: _Headline(
              value: AppStrings.storageCacheBytes(usage.totalBytes),
              suffix: AppStrings.storageCacheLimit(usage.quotaBytes),
            ),
          ),
        ),
        const SizedBox(height: 10),
        _UsageBar(
          fraction: usage.totalBytes / usage.quotaBytes,
          markerFraction: usage.evictionThresholdBytes / usage.quotaBytes,
        ),
        const SizedBox(height: 8),
        _Hint(cleanup),
        if (!isDesktop) _Hint(ago),
        for (final LastfmCacheCategory category in usage.shared)
          _CategoryRow(category: category, isDesktop: isDesktop),
        const SizedBox(height: 14),
        Row(
          children: <Widget>[
            const Expanded(
              child: Text(
                AppStrings.storageCachePersonal,
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textPrimary,
                ),
              ),
            ),
            Text(
              AppStrings.storageCacheBytes(usage.privateBytes),
              style: AppTypography.chip.copyWith(
                fontSize: 12,
                color: AppColors.textMuted,
              ),
            ),
          ],
        ),
        if (isDesktop) ...<Widget>[const SizedBox(height: 8), _Hint(ago)],
      ],
    );
  }
}

class _CategoryRow extends StatelessWidget {
  const _CategoryRow({required this.category, required this.isDesktop});

  final LastfmCacheCategory category;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    final String amount = isDesktop
        ? AppStrings.storageCacheShare(category.bytes, category.quotaBytes)
        : '${AppStrings.storageCacheBytes(category.bytes)} / '
              '${AppStrings.storageCacheBytes(category.quotaBytes)}';
    final String name = AppStrings.storageCacheCategory(category.category);
    return Padding(
      padding: const EdgeInsets.only(top: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Row(
            children: <Widget>[
              Flexible(
                child: Text(
                  name,
                  style: AppTypography.cardTitle.copyWith(fontSize: 13),
                ),
              ),
              if (category.isFrozen) ...<Widget>[
                const SizedBox(width: 8),
                // Texto y símbolo, no solo color (accesibilidad).
                Text(
                  '❄ ${AppStrings.storageCacheFrozen}',
                  style: AppTypography.chip.copyWith(
                    fontSize: 11,
                    color: AppColors.textMuted,
                  ),
                ),
              ],
              const Spacer(),
              Text(
                amount,
                style: AppTypography.chip.copyWith(
                  fontSize: 12,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          _UsageBar(fraction: category.bytes / category.quotaBytes, thin: true),
        ],
      ),
    );
  }
}
