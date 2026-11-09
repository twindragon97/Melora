/// Confirmación de «Make owner» (M24a-6 C1; móvil 08 y escritorio D08 de
/// `docs/design/m24a-*.html`): traspasar la propiedad pidiendo la contraseña.
///
/// La vista no habla con el servidor: recibe [MakeOwnerView.onConfirm], que
/// devuelve el fallo o `null` si se traspasó. Tras el `null` la propia vista se
/// cierra con el navegador de su ruta. La contraseña ya es la reautenticación,
/// así que un error de contraseña se queda en el campo y la sesión sigue.
library;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../ui/strings/app_strings.dart';
import 'admin_invite_create.dart' show AdminFlowBanner;

/// Por qué no se traspasó: [passwordError] va bajo el campo, [message] en un
/// aviso de la hoja. Uno de los dos.
class MakeOwnerFailure {
  const MakeOwnerFailure.password(String this.passwordError) : message = null;
  const MakeOwnerFailure.banner(String this.message) : passwordError = null;

  final String? passwordError;
  final String? message;
}

/// Abre la confirmación: hoja inferior en móvil (08), diálogo en escritorio
/// (D08). No se cierra tocando fuera: durante la espera sería abandonar un
/// traspaso en vuelo sin saber su resultado.
Future<void> showMakeOwnerConfirm(
  BuildContext context, {
  required String name,
  required bool isDesktop,
  required Future<MakeOwnerFailure?> Function(
    BuildContext sheetContext,
    String password,
  )
  onConfirm,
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
                  child: MakeOwnerView(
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
            padding: EdgeInsets.fromLTRB(
              20,
              14,
              20,
              28 + MediaQuery.viewInsetsOf(sheetContext).bottom,
            ),
            child: MakeOwnerView(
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

class MakeOwnerView extends ConsumerStatefulWidget {
  const MakeOwnerView({
    required this.name,
    required this.onConfirm,
    required this.onCancel,
    super.key,
  });

  /// Nombre visible de la cuenta que pasaría a ser Owner.
  final String name;

  /// Recibe el contexto de la propia hoja (vivo mientras está abierta) y la
  /// contraseña tal cual; devuelve el fallo, o `null` si se traspasó.
  final Future<MakeOwnerFailure?> Function(
    BuildContext sheetContext,
    String password,
  )
  onConfirm;
  final VoidCallback onCancel;

  @override
  ConsumerState<MakeOwnerView> createState() => _MakeOwnerViewState();
}

class _MakeOwnerViewState extends ConsumerState<MakeOwnerView> {
  final TextEditingController _password = TextEditingController();
  bool _isTransferring = false;

  /// Persisten hasta el siguiente intento: un toast se perdería.
  String? _passwordError;
  String? _bannerMessage;

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  void _announce(String message) {
    SemanticsService.sendAnnouncement(
      View.of(context),
      message,
      Directionality.of(context),
    );
  }

  Future<void> _confirm() async {
    if (_isTransferring) {
      return;
    }
    if (_password.text.isEmpty) {
      setState(() => _passwordError = AppStrings.makeOwnerEmptyPassword);
      _announce(AppStrings.makeOwnerEmptyPassword);
      return;
    }
    setState(() {
      _isTransferring = true;
      _passwordError = null;
      _bannerMessage = null;
    });
    MakeOwnerFailure? failure;
    try {
      failure = await widget.onConfirm(context, _password.text);
    } on Object catch (exception, stackTrace) {
      // Una excepción no puede dejar la hoja bloqueada: acaba como error
      // visible, pero no se traga: se informa igual que en el resto del cliente.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: exception,
          stack: stackTrace,
          library: 'admin_make_owner',
          context: ErrorDescription('while transferring ownership'),
        ),
      );
      failure = const MakeOwnerFailure.banner(AppStrings.makeOwnerFailed);
    }
    if (!mounted) {
      return;
    }
    if (failure == null) {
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
      _isTransferring = false;
      _passwordError = failure!.passwordError;
      _bannerMessage = failure.message;
      if (_passwordError != null) {
        // Se conserva lo escrito y se selecciona entero: escribir encima corrige.
        _password.selection = TextSelection(
          baseOffset: 0,
          extentOffset: _password.text.length,
        );
      }
    });
    final String? spoken = failure.passwordError;
    if (spoken != null) {
      // El aviso de la hoja es región viva; el error de campo no.
      _announce(spoken);
    }
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final bool isDesktop = shell == MeloraShell.desktop;
    final String name = widget.name;
    final double gap = isDesktop ? 16 : 12;
    final Widget cancel = _SheetButton(
      key: const ValueKey<String>('make-owner-cancel'),
      label: AppStrings.cancel,
      isSecondary: true,
      isDesktop: isDesktop,
      shell: shell,
      onPressed: _isTransferring ? null : widget.onCancel,
    );
    final Widget confirm = _SheetButton(
      key: const ValueKey<String>('make-owner-confirm'),
      label: _isTransferring
          ? AppStrings.makeOwnerTransferring
          : AppStrings.makeOwnerAction,
      isSecondary: false,
      isDesktop: isDesktop,
      shell: shell,
      isBusy: _isTransferring,
      onPressed: _isTransferring ? null : _confirm,
    );
    return PopScope(
      canPop: !_isTransferring,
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
            AppStrings.makeOwnerTitle(name),
            style: AppTypography.sheetTitle.copyWith(
              fontSize: isDesktop ? 20 : 19,
              letterSpacing: isDesktop ? -0.6 : -0.5,
            ),
          ),
          SizedBox(height: gap),
          Text(
            AppStrings.makeOwnerBody(name),
            style: TextStyle(
              fontSize: 13.5,
              height: isDesktop ? 1.55 : 1.45,
              fontWeight: FontWeight.w500,
              color: AppColors.textMuted,
            ),
          ),
          SizedBox(height: gap),
          _PasswordField(
            controller: _password,
            errorText: _passwordError,
            isDesktop: isDesktop,
            isEnabled: !_isTransferring,
            onChanged: (_) {
              if (_passwordError != null) {
                setState(() => _passwordError = null);
              }
            },
            onSubmitted: (_) => _confirm(),
          ),
          if (_bannerMessage != null) ...<Widget>[
            SizedBox(height: gap),
            AdminFlowBanner(
              _bannerMessage!,
              radius: isDesktop ? 12 : 14,
              key: const ValueKey<String>('make-owner-error'),
            ),
          ],
          SizedBox(height: gap),
          if (isDesktop)
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: <Widget>[cancel, const SizedBox(width: 10), confirm],
            )
          else ...<Widget>[confirm, const SizedBox(height: 12), cancel],
        ],
      ),
    );
  }
}

/// `.field` de los marcos: etiqueta de 12 px, campo y, si falla, el motivo.
class _PasswordField extends StatelessWidget {
  const _PasswordField({
    required this.controller,
    required this.errorText,
    required this.isDesktop,
    required this.isEnabled,
    required this.onChanged,
    required this.onSubmitted,
  });

  final TextEditingController controller;
  final String? errorText;
  final bool isDesktop;
  final bool isEnabled;
  final ValueChanged<String> onChanged;
  final ValueChanged<String> onSubmitted;

  @override
  Widget build(BuildContext context) {
    final BorderRadius radius = BorderRadius.circular(isDesktop ? 12 : 14);
    final bool hasError = errorText != null;
    final OutlineInputBorder border = OutlineInputBorder(
      borderRadius: radius,
      borderSide: BorderSide(
        color: hasError
            ? AppColors.deleteBullet
            : AppColors.tint(Colors.white, 0.1),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        const Text(
          AppStrings.makeOwnerPassword,
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            color: AppColors.textSecondary,
          ),
        ),
        const SizedBox(height: 7),
        TextField(
          key: const ValueKey<String>('make-owner-password'),
          controller: controller,
          enabled: isEnabled,
          obscureText: true,
          autofocus: true,
          textInputAction: TextInputAction.done,
          onChanged: onChanged,
          onSubmitted: onSubmitted,
          cursorColor: AppColors.blue,
          style: const TextStyle(
            fontSize: 14,
            fontWeight: FontWeight.w500,
            color: AppColors.textPrimary,
          ),
          decoration: InputDecoration(
            filled: true,
            fillColor: isDesktop ? AppColors.app : AppColors.surface,
            isDense: true,
            contentPadding: EdgeInsets.symmetric(
              horizontal: 14,
              vertical: isDesktop ? 14 : 16,
            ),
            border: border,
            enabledBorder: border,
            disabledBorder: border,
            focusedBorder: hasError
                ? border
                : OutlineInputBorder(
                    borderRadius: radius,
                    borderSide: const BorderSide(color: AppColors.blue),
                  ),
          ),
        ),
        if (hasError) ...<Widget>[
          const SizedBox(height: 7),
          Semantics(
            liveRegion: true,
            child: Text(
              errorText!,
              key: const ValueKey<String>('make-owner-password-error'),
              style: const TextStyle(
                fontSize: 12,
                height: 1.45,
                fontWeight: FontWeight.w500,
                color: AppColors.deleteLabel,
              ),
            ),
          ),
        ],
      ],
    );
  }
}

/// `.btn` y `.btn.sec` de los marcos. `onPressed == null` es deshabilitado:
/// se atenúa y deja de responder.
class _SheetButton extends StatelessWidget {
  const _SheetButton({
    required this.label,
    required this.isSecondary,
    required this.isDesktop,
    required this.shell,
    required this.onPressed,
    this.isBusy = false,
    super.key,
  });

  final String label;
  final bool isSecondary;
  final bool isDesktop;
  final MeloraShell shell;
  final VoidCallback? onPressed;
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    final bool isEnabled = onPressed != null;
    // Con reduceMotion el texto «Transferring…» ya dice que hay una espera.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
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
              gradient: isSecondary ? null : AppGradients.primary(shell),
              color: isSecondary && !isDesktop
                  ? AppColors.tint(Colors.white, 0.07)
                  : null,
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
                    color: isSecondary ? AppColors.textSecondary : Colors.white,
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
