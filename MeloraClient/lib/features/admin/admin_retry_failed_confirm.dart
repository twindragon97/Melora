/// Confirmación de «Retry failed jobs» (M24c-6; móvil 07 y escritorio D07 de
/// `docs/design/m24c-*.html`, textos de D-344).
///
/// Es presentacional: recibe cuántos jobs se reintentarán y cuántos no, y
/// devuelve el control por callbacks. No llama al repositorio ni interpreta el
/// 409: eso lo hace quien pasa `onConfirm`.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_invite_create.dart' show AdminFlowButton;

/// Hoja inferior en móvil (07), diálogo en escritorio (D07).
///
/// Al pulsar «Retry N» se llama a `onConfirm` y mientras su Future no termina
/// el botón queda «en vuelo» (deshabilitado, con «Retrying…») y la hoja no se
/// puede cerrar. Cuando termina, se cierra y devuelve `true`; «Cancel» o cerrar
/// por fuera devuelven `false`. Si `onConfirm` lanza, la hoja sale del estado
/// en vuelo y la excepción sigue su camino: quien la pasa debe tratar sus
/// errores dentro.
Future<bool> showRetryFailedConfirm(
  BuildContext context, {
  required bool isDesktop,
  required int retryableCount,
  required int permanentCount,
  required Future<void> Function() onConfirm,
  bool countChanged = false,
}) {
  Widget content() => _RetryFailedHost(
    countChanged: countChanged,
    isDesktop: isDesktop,
    retryableCount: retryableCount,
    permanentCount: permanentCount,
    onConfirm: onConfirm,
  );
  final Future<bool?> confirmed = isDesktop
      ? showDialog<bool>(
          context: context,
          useRootNavigator: true,
          barrierColor: AppColors.sheetScrim,
          builder: (BuildContext dialogContext) => Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 520),
              child: Material(
                type: MaterialType.transparency,
                child: Container(
                  padding: const EdgeInsets.all(24),
                  decoration: BoxDecoration(
                    color: AppColors.surface,
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: AppColors.modalBorder),
                    // `0 40px 80px -30px` del `.modal`.
                    boxShadow: <BoxShadow>[
                      BoxShadow(
                        color: AppColors.modalShadow,
                        offset: const Offset(0, 40),
                        blurRadius: 80,
                        spreadRadius: -30,
                      ),
                    ],
                  ),
                  child: content(),
                ),
              ),
            ),
          ),
        )
      : showModalBottomSheet<bool>(
          context: context,
          useRootNavigator: true,
          isScrollControlled: true,
          // El arrastre hace `Navigator.pop` directo y `PopScope` no lo
          // frena: con el POST en vuelo cerraría la hoja. Se cierra con
          // «Cancel» o tocando fuera.
          enableDrag: false,
          backgroundColor: Colors.transparent,
          barrierColor: AppColors.sheetScrim,
          builder: (BuildContext sheetContext) => DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: const BorderRadius.vertical(
                top: Radius.circular(26),
              ),
              border: Border(
                top: BorderSide(color: AppColors.interactiveFillHighlight),
              ),
            ),
            child: SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
                child: content(),
              ),
            ),
          ),
        );
  return confirmed.then((bool? value) => value ?? false);
}

class _RetryFailedHost extends StatefulWidget {
  const _RetryFailedHost({
    required this.isDesktop,
    required this.retryableCount,
    required this.permanentCount,
    required this.onConfirm,
    required this.countChanged,
  });

  final bool isDesktop;
  final int retryableCount;
  final int permanentCount;
  final bool countChanged;
  final Future<void> Function() onConfirm;

  @override
  State<_RetryFailedHost> createState() => _RetryFailedHostState();
}

class _RetryFailedHostState extends State<_RetryFailedHost> {
  bool _isInFlight = false;

  Future<void> _confirm() async {
    if (_isInFlight) {
      return;
    }
    setState(() => _isInFlight = true);
    try {
      await widget.onConfirm();
    } catch (_) {
      if (mounted) {
        setState(() => _isInFlight = false);
      }
      rethrow;
    }
    if (mounted) {
      Navigator.of(context).pop(true);
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: !_isInFlight,
      child: AdminRetryConfirm(
        isDesktop: widget.isDesktop,
        retryableCount: widget.retryableCount,
        permanentCount: widget.permanentCount,
        isInFlight: _isInFlight,
        countChanged: widget.countChanged,
        onConfirm: _confirm,
        onCancel: () => Navigator.of(context).pop(false),
      ),
    );
  }
}

/// Contenido de la confirmación. `permanentCount == 0` oculta la línea de los
/// que no se reintentarán.
class AdminRetryConfirm extends StatelessWidget {
  const AdminRetryConfirm({
    required this.isDesktop,
    required this.retryableCount,
    required this.permanentCount,
    required this.onConfirm,
    required this.onCancel,
    this.isInFlight = false,
    this.countChanged = false,
    super.key,
  });

  final bool isDesktop;
  final int retryableCount;
  final int permanentCount;
  final bool isInFlight;

  /// La confirmación se reabre porque la cifra cambió bajo la persona.
  final bool countChanged;
  final VoidCallback onConfirm;
  final VoidCallback onCancel;

  @override
  Widget build(BuildContext context) {
    final double gap = isDesktop ? 16 : 12;
    // Móvil: ambos párrafos son `.hint` (1.45); escritorio: el primero es
    // `.lead` (1.55) y el segundo `.hint` (1.45).
    final TextStyle bodyStyle = TextStyle(
      fontSize: 13.5,
      height: isDesktop ? 1.55 : 1.45,
      fontWeight: FontWeight.w500,
      color: AppColors.textMuted,
    );
    final Widget cancel = AdminFlowButton(
      key: const ValueKey<String>('retry-failed-cancel'),
      label: AppStrings.cancel,
      isSecondary: true,
      isDesktop: isDesktop,
      isBusy: isInFlight,
      onPressed: onCancel,
    );
    final Widget confirm = AdminFlowButton(
      key: const ValueKey<String>('retry-failed-confirm'),
      label: isInFlight
          ? AppStrings.adminRetryInFlight
          : AppStrings.adminRetryConfirmAction(retryableCount),
      isDesktop: isDesktop,
      isBusy: isInFlight,
      onPressed: onConfirm,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (!isDesktop) ...<Widget>[
          Center(
            child: Container(
              width: 42,
              height: 4,
              decoration: BoxDecoration(
                color: AppColors.tint(Colors.white, 0.18),
                borderRadius: BorderRadius.circular(3),
              ),
            ),
          ),
          // 6 px de margen de `.grab` más 12 px de `gap` de `.sheet`.
          const SizedBox(height: 18),
        ],
        if (countChanged) ...<Widget>[
          // Anuncia por sí sola que la cifra no es la que la persona vio.
          Semantics(
            liveRegion: true,
            child: Text(
              AppStrings.adminRetryCountChanged,
              key: const ValueKey<String>('retry-failed-count-changed'),
              style: TextStyle(
                fontSize: 13.5,
                height: 1.55,
                fontWeight: FontWeight.w700,
                color: AppColors.warningLight,
              ),
            ),
          ),
          SizedBox(height: gap),
        ],
        Text(
          AppStrings.adminRetryConfirmTitle(retryableCount),
          style: AppTypography.sheetTitle.copyWith(
            fontSize: isDesktop ? 20 : 19,
            letterSpacing: isDesktop ? -0.6 : -0.5,
          ),
        ),
        SizedBox(height: gap),
        Text(AppStrings.adminRetryConfirmBody, style: bodyStyle),
        if (permanentCount > 0) ...<Widget>[
          SizedBox(height: gap),
          Text(
            AppStrings.adminRetryConfirmPermanent(permanentCount),
            style: bodyStyle.copyWith(
              fontSize: isDesktop ? 13 : 13.5,
              height: 1.45,
            ),
          ),
        ],
        SizedBox(height: gap),
        if (isInFlight)
          // Anuncia la espera a lector de pantalla sin depender de la rueda.
          Semantics(
            liveRegion: true,
            label: AppStrings.adminRetryInFlight,
            child: const SizedBox.shrink(),
          ),
        if (isDesktop)
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: <Widget>[cancel, const SizedBox(width: 10), confirm],
          )
        else ...<Widget>[confirm, const SizedBox(height: 12), cancel],
      ],
    );
  }
}
