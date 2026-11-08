/// Hoja de reautenticación (M24a-4, D-339; marco 08 del móvil y su equivalente
/// de escritorio en `docs/design/m24a-*.html`).
///
/// Una acción crítica responde `403 auth.reauth_required` cuando la sesión no
/// ha confirmado la contraseña hace poco. [runWithRecentReauth] ejecuta la
/// acción, y si lo pide abre esta hoja y, solo si la contraseña es correcta,
/// la reintenta una vez.
library;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsService;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/auth_repository.dart';
import '../../data/api/reauth_result.dart';
import '../../state/session_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/strings/app_strings.dart';
import '../onboarding/onboarding_widgets.dart';

/// Ejecuta [action]; si su resultado dice que hace falta reautenticarse
/// ([needsReauth], p. ej. un `403 auth.reauth_required`), abre la hoja y, si la
/// contraseña es correcta, vuelve a ejecutar [action] **una sola vez** y
/// devuelve ese segundo resultado (sea el que sea: no hay bucle).
///
/// Devuelve `null` si el usuario cancela o cierra la hoja: la acción no se
/// reintenta y no se muestra ningún error. Usar un `T` no nulo (un sealed de
/// resultado) para distinguir ese `null` de un resultado de la acción.
Future<T?> runWithRecentReauth<T>(
  BuildContext context,
  Future<T> Function() action, {
  required bool Function(T result) needsReauth,
}) async {
  final T first = await action();
  if (!needsReauth(first)) {
    return first;
  }
  if (!context.mounted) {
    return null;
  }
  final bool confirmed = await showReauthSheet(context);
  if (!confirmed) {
    return null;
  }
  return action();
}

/// Abre la hoja (móvil) o el diálogo (escritorio). `true` si el servidor
/// aceptó la contraseña; `false` si el usuario canceló.
Future<bool> showReauthSheet(BuildContext context) async {
  final bool? confirmed = await showMeloraSheet<bool>(
    context: context,
    title: AppStrings.reauthTitle,
    subtitle: AppStrings.reauthHint,
    cancelOnMobile: true,
    children: const <Widget>[ReauthForm()],
  );
  return confirmed ?? false;
}

class ReauthForm extends ConsumerStatefulWidget {
  const ReauthForm({super.key});

  @override
  ConsumerState<ReauthForm> createState() => _ReauthFormState();
}

class _ReauthFormState extends ConsumerState<ReauthForm> {
  final TextEditingController _password = TextEditingController();
  String? _passwordError;

  /// Error de red, servidor o límite: persistente hasta el siguiente intento.
  String? _banner;
  bool _checking = false;

  @override
  void dispose() {
    _password.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_checking) {
      return;
    }
    if (_password.text.isEmpty) {
      setState(() => _passwordError = AppStrings.reauthEmptyPassword);
      SemanticsService.sendAnnouncement(
        View.of(context),
        AppStrings.reauthEmptyPassword,
        Directionality.of(context),
      );
      return;
    }
    setState(() {
      _checking = true;
      _passwordError = null;
      _banner = null;
    });
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final NavigatorState navigator = Navigator.of(context, rootNavigator: true);
    // La contraseña va tal cual: recortarla la cambiaría.
    final ReauthResult result = baseUrl == null
        ? const ReauthFailure()
        : await ref
              .read(authRepositoryProvider)
              .reauth(baseUrl: baseUrl, password: _password.text);
    if (!mounted) {
      return;
    }
    if (result is ReauthSuccess) {
      navigator.pop(true);
      return;
    }
    setState(() {
      _checking = false;
      switch (result) {
        case ReauthWrongPassword():
          _passwordError = AppStrings.reauthWrongPassword;
          // Se conserva lo escrito y se selecciona entero: escribir encima
          // corrige, y no hay que reescribirlo todo por una letra.
          _password.selection = TextSelection(
            baseOffset: 0,
            extentOffset: _password.text.length,
          );
        case ReauthRateLimited(:final Duration retryAfter):
          _banner = AppStrings.reauthRateLimited(
            retryAfter.inSeconds < 1 ? 1 : retryAfter.inSeconds,
          );
        case ReauthUnavailable():
          _banner = AppStrings.reauthUnavailable;
        default:
          _banner = AppStrings.reauthFailed;
      }
    });
    if (_passwordError != null) {
      // El banner es región viva y ya se anuncia; el error de campo no.
      SemanticsService.sendAnnouncement(
        View.of(context),
        _passwordError!,
        Directionality.of(context),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          MeloraTextField(
            label: AppStrings.reauthPassword,
            controller: _password,
            obscureText: true,
            autofocus: true,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _submit(),
            errorText: _passwordError,
            onChanged: (_) => setState(() => _passwordError = null),
          ),
          if (_banner != null) ...<Widget>[
            const SizedBox(height: 14),
            StatusBanner(
              color: AppColors.error,
              icon: Icons.error_outline,
              title: _banner!,
              announce: true,
            ),
          ],
          const SizedBox(height: 14),
          _continueButton(shell),
          const SizedBox(height: 10),
        ],
      ),
    );
  }

  Widget _continueButton(MeloraShell shell) {
    // R11: con movimiento reducido no hay rueda; «Checking…» basta.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final String label = _checking
        ? AppStrings.reauthChecking
        : AppStrings.reauthContinue;
    return Semantics(
      button: true,
      enabled: !_checking,
      excludeSemantics: true,
      label: label,
      onTap: _checking ? null : _submit,
      child: GestureDetector(
        onTap: _checking ? null : _submit,
        child: Container(
          height: 48,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            gradient: AppGradients.primary(shell),
            borderRadius: BorderRadius.circular(14),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              if (_checking && !reduceMotion) ...<Widget>[
                const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: AppColors.textPrimary,
                  ),
                ),
                const SizedBox(width: 10),
              ],
              Text(
                label,
                style: AppTypography.button.copyWith(
                  color: AppColors.textPrimary,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
