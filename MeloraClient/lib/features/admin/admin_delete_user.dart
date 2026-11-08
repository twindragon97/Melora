/// Confirmación de «Delete user…» (M24a-5 C1a; móvil 07 y escritorio D07 de
/// `docs/design/m24a-*.html`): qué se borra, qué se conserva y que no hay vuelta
/// atrás.
///
/// La vista no habla con el servidor: recibe [DeleteUserConfirmView.onConfirm],
/// que devuelve el texto del error o `null` si se borró. Tras el `null` la
/// propia vista se cierra con el navegador de su ruta.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_invite_create.dart' show AdminFlowBanner;

/// Abre la confirmación: hoja inferior en móvil (07), diálogo en escritorio
/// (D07). No se cierra tocando fuera: durante la espera sería abandonar un
/// borrado en vuelo sin saber su resultado.
Future<void> showDeleteUserConfirm(
  BuildContext context, {
  required String name,
  required bool isDesktop,
  required Future<String?> Function(BuildContext sheetContext) onConfirm,
}) {
  if (isDesktop) {
    return showDialog<void>(
      context: context,
      useRootNavigator: true,
      barrierDismissible: false,
      barrierColor: AppColors.sheetScrim,
      builder: (BuildContext dialogContext) {
        return Center(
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
                  boxShadow: const <BoxShadow>[
                    BoxShadow(
                      color: AppColors.modalShadow,
                      offset: Offset(0, 40),
                      blurRadius: 80,
                      spreadRadius: -30,
                    ),
                  ],
                ),
                child: SingleChildScrollView(
                  child: DeleteUserConfirmView(
                    name: name,
                    onConfirm: onConfirm,
                    onCancel: () => Navigator.of(dialogContext).pop(),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
  return showModalBottomSheet<void>(
    context: context,
    useRootNavigator: true,
    isScrollControlled: true,
    isDismissible: false,
    enableDrag: false,
    backgroundColor: Colors.transparent,
    barrierColor: AppColors.sheetScrim,
    builder: (BuildContext sheetContext) {
      return DecoratedBox(
        decoration: const BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.vertical(top: Radius.circular(26)),
          border: Border(
            top: BorderSide(color: AppColors.interactiveFillHighlight),
          ),
        ),
        child: SafeArea(
          top: false,
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(20, 14, 20, 28),
            child: DeleteUserConfirmView(
              name: name,
              onConfirm: onConfirm,
              onCancel: () => Navigator.of(sheetContext).pop(),
            ),
          ),
        ),
      );
    },
  );
}

class DeleteUserConfirmView extends ConsumerStatefulWidget {
  const DeleteUserConfirmView({
    required this.name,
    required this.onConfirm,
    required this.onCancel,
    super.key,
  });

  /// Nombre visible de la cuenta.
  final String name;

  /// Recibe el contexto de la propia hoja (vivo mientras está abierta) y
  /// devuelve el texto del error, o `null` si el borrado salió bien.
  final Future<String?> Function(BuildContext sheetContext) onConfirm;
  final VoidCallback onCancel;

  @override
  ConsumerState<DeleteUserConfirmView> createState() =>
      _DeleteUserConfirmViewState();
}

class _DeleteUserConfirmViewState extends ConsumerState<DeleteUserConfirmView> {
  bool _isDeleting = false;

  /// Persiste hasta el siguiente intento: un toast se perdería.
  String? _errorMessage;

  Future<void> _confirm() async {
    if (_isDeleting) {
      return;
    }
    setState(() {
      _isDeleting = true;
      _errorMessage = null;
    });
    String? error;
    try {
      error = await widget.onConfirm(context);
    } on Object catch (exception, stackTrace) {
      // Una excepción no puede dejar la hoja bloqueada: acaba como error
      // visible, pero no se traga: se informa igual que en el resto del cliente.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: exception,
          stack: stackTrace,
          library: 'admin_delete_user',
          context: ErrorDescription('while confirming the account deletion'),
        ),
      );
      error = AppStrings.deleteUserFailed;
    }
    if (!mounted) {
      return;
    }
    if (error == null) {
      // Sólo quita la ruta propia: `pop` si está arriba y `removeRoute` si otra
      // hubiera quedado encima; si ya no está activa, no toca nada.
      final ModalRoute<dynamic>? route = ModalRoute.of(context);
      if (route == null || !route.isActive) {
        return;
      }
      if (route.isCurrent) {
        Navigator.of(context).pop();
      } else {
        Navigator.of(context).removeRoute(route);
      }
      return;
    }
    setState(() {
      _isDeleting = false;
      _errorMessage = error;
    });
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final String name = widget.name;
    final Widget cancel = _ConfirmButton(
      key: const ValueKey<String>('delete-user-cancel'),
      label: AppStrings.cancel,
      kind: _ButtonKind.secondary,
      isDesktop: isDesktop,
      onPressed: _isDeleting ? null : widget.onCancel,
    );
    final Widget delete = _ConfirmButton(
      key: const ValueKey<String>('delete-user-confirm'),
      label: _isDeleting
          ? AppStrings.deleteUserDeleting
          : AppStrings.deleteUserAction(name),
      kind: _ButtonKind.danger,
      isDesktop: isDesktop,
      isBusy: _isDeleting,
      onPressed: _isDeleting ? null : _confirm,
    );
    return PopScope(
      canPop: !_isDeleting,
      child: Column(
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
          Text(
            AppStrings.deleteUserTitle(name),
            style: AppTypography.sheetTitle.copyWith(
              fontSize: isDesktop ? 20 : 19,
              letterSpacing: isDesktop ? -0.6 : -0.5,
            ),
          ),
          SizedBox(height: isDesktop ? 16 : 12),
          _SectionLabel(
            AppStrings.deleteUserWillBeDeleted,
            color: AppColors.deleteLabel,
            bulletColor: AppColors.deleteBullet,
            isDesktop: isDesktop,
            items: <String>[
              AppStrings.deleteUserDeletedLibrary,
              AppStrings.deleteUserDeletedPlaylists(name),
              AppStrings.deleteUserDeletedHistory,
            ],
          ),
          SizedBox(height: isDesktop ? 16 : 12),
          _SectionLabel(
            AppStrings.deleteUserWillBeKept,
            color: AppColors.keepGreen,
            bulletColor: AppColors.keepGreen,
            isDesktop: isDesktop,
            items: <String>[
              AppStrings.deleteUserKeptAudio,
              AppStrings.deleteUserKeptAudit,
            ],
          ),
          SizedBox(height: isDesktop ? 16 : 12),
          const Text(
            AppStrings.deleteUserIrreversible,
            style: TextStyle(
              fontSize: 12,
              height: 1.45,
              fontWeight: FontWeight.w500,
              color: AppColors.textMuted,
            ),
          ),
          if (_errorMessage != null) ...<Widget>[
            SizedBox(height: isDesktop ? 16 : 12),
            AdminFlowBanner(
              _errorMessage!,
              radius: isDesktop ? 12 : 14,
              key: const ValueKey<String>('delete-user-error'),
            ),
          ],
          SizedBox(height: isDesktop ? 16 : 12),
          if (isDesktop)
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: <Widget>[cancel, const SizedBox(width: 10), delete],
            )
          else ...<Widget>[delete, const SizedBox(height: 12), cancel],
        ],
      ),
    );
  }
}

class _SectionLabel extends StatelessWidget {
  const _SectionLabel(
    this.title, {
    required this.color,
    required this.bulletColor,
    required this.items,
    required this.isDesktop,
  });

  final String title;
  final Color color;
  final Color bulletColor;
  final List<String> items;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          title.toUpperCase(),
          style: TextStyle(
            fontSize: 11.5,
            fontWeight: FontWeight.w700,
            letterSpacing: 1.2,
            color: color,
          ),
        ),
        // `.lbl` y `.ul` son hijos del flex: `gap` de `.modal` (16) o `.sheet` (12).
        SizedBox(height: isDesktop ? 16 : 12),
        for (final String item in items)
          Padding(
            padding: const EdgeInsets.only(left: 4),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Padding(
                  padding: const EdgeInsets.only(top: 8, right: 10),
                  child: Container(
                    width: 5,
                    height: 5,
                    decoration: BoxDecoration(
                      color: bulletColor,
                      shape: BoxShape.circle,
                    ),
                  ),
                ),
                Expanded(
                  child: Text(
                    item,
                    style: TextStyle(
                      fontSize: 13,
                      height: isDesktop ? 1.7 : 1.6,
                      fontWeight: FontWeight.w500,
                      color: AppColors.textSecondary,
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

enum _ButtonKind { secondary, danger }

/// `.btn` / `.btn.sec` / `.btn.danger` de los marcos. `onPressed == null` es
/// deshabilitado: se atenúa y deja de responder.
class _ConfirmButton extends StatelessWidget {
  const _ConfirmButton({
    required this.label,
    required this.kind,
    required this.isDesktop,
    required this.onPressed,
    this.isBusy = false,
    super.key,
  });

  final String label;
  final _ButtonKind kind;
  final bool isDesktop;
  final VoidCallback? onPressed;
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    final bool isSecondary = kind == _ButtonKind.secondary;
    final bool isEnabled = onPressed != null;
    // Con reduceMotion el texto «Deleting…» ya dice que hay una espera.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final Color foreground = isSecondary
        ? AppColors.textSecondary
        : Colors.white;
    return Semantics(
      button: true,
      enabled: isEnabled,
      child: GestureDetector(
        onTap: onPressed,
        child: Opacity(
          opacity: isBusy ? 0.75 : (isEnabled ? 1 : 0.45),
          child: Container(
            height: isDesktop ? 44 : 50,
            padding: isDesktop
                ? const EdgeInsets.symmetric(horizontal: 22)
                : EdgeInsets.zero,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: isSecondary
                  ? (isDesktop ? null : AppColors.tint(Colors.white, 0.07))
                  : AppColors.dangerFill,
              border: isSecondary && isDesktop
                  ? Border.all(color: AppColors.tint(Colors.white, 0.12))
                  : null,
              borderRadius: BorderRadius.circular(isDesktop ? 12 : 15),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                if (isBusy && !reduceMotion) ...<Widget>[
                  const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: Colors.white,
                    ),
                  ),
                  const SizedBox(width: 9),
                ],
                Text(
                  label,
                  style: AppTypography.button.copyWith(
                    fontSize: isDesktop ? 13.5 : 14,
                    color: foreground,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
