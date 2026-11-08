/// Resultado de «Reset password»: el enlace de un solo uso, mostrado una vez
/// (M24a-4 C1b; móvil 06 y escritorio D06 de `docs/design/m24a-*.html`).
///
/// El enlace vive solo en [IssuedCredentialReset], que recibe esta vista: no
/// hay proveedor ni ruta con nombre que lo conserve, así que al cerrar no se
/// puede volver a ver (el servidor tampoco lo da otra vez).
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_users_repository.dart';
import '../../state/link_sharer.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import 'admin_invite_create.dart' show AdminFlowBanner, AdminFlowButton;

/// Abre el resultado: página en móvil (06), diálogo en escritorio (D06).
Future<void> showResetLinkResult(
  BuildContext context, {
  required String name,
  required IssuedCredentialReset reset,
  required bool isDesktop,
}) {
  if (isDesktop) {
    return showDialog<void>(
      context: context,
      useRootNavigator: true,
      // Con el enlace en pantalla, tocar fuera lo perdería sin querer.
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
                  border: Border.all(color: AppColors.cardBorder),
                ),
                child: SingleChildScrollView(
                  child: ResetLinkView(
                    name: name,
                    reset: reset,
                    onClose: () => Navigator.of(dialogContext).pop(),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
  return Navigator.of(context, rootNavigator: true).push<void>(
    MaterialPageRoute<void>(
      builder: (BuildContext pageContext) {
        return Scaffold(
          backgroundColor: AppColors.app,
          body: SafeArea(
            bottom: false,
            child: ListView(
              padding: const EdgeInsets.fromLTRB(
                pageSideGap,
                pageTopGap,
                pageSideGap,
                pageBottomGap,
              ),
              children: <Widget>[
                ResetLinkView(
                  name: name,
                  reset: reset,
                  onClose: () => Navigator.of(pageContext).pop(),
                ),
              ],
            ),
          ),
        );
      },
    ),
  );
}

class ResetLinkView extends ConsumerStatefulWidget {
  const ResetLinkView({
    required this.name,
    required this.reset,
    required this.onClose,
    super.key,
  });

  final String name;
  final IssuedCredentialReset reset;
  final VoidCallback onClose;

  @override
  ConsumerState<ResetLinkView> createState() => _ResetLinkViewState();
}

class _ResetLinkViewState extends ConsumerState<ResetLinkView> {
  bool _linkCopied = false;
  bool _isSharing = false;

  /// Error de Share, junto a la acción que lo causó; sigue hasta el siguiente
  /// intento o hasta copiar.
  String? _errorMessage;

  Future<void> _copy() async {
    await Clipboard.setData(ClipboardData(text: widget.reset.link));
    if (!mounted) {
      return;
    }
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.inviteLinkCopied);
    setState(() {
      _linkCopied = true;
      if (_errorMessage == AppStrings.inviteShareFailed) {
        _errorMessage = null;
      }
    });
  }

  Future<void> _share() async {
    // En Android una segunda llamada abre otra hoja apilada.
    if (_isSharing) {
      return;
    }
    _isSharing = true;
    setState(() => _errorMessage = null);
    try {
      await ref.read(linkSharerProvider)(widget.reset.link);
    } on Object {
      // Nunca se registra el enlace: es un secreto de un solo uso.
      if (mounted) {
        setState(() => _errorMessage = AppStrings.inviteShareFailed);
      }
    } finally {
      _isSharing = false;
    }
  }

  /// «10.0.2.2:8000»: host y puerto del enlace, sin esquema ni ruta.
  static String _addressOf(String link) {
    final Uri uri = Uri.parse(link);
    return uri.hasPort ? '${uri.host}:${uri.port}' : uri.host;
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final double gap = isDesktop ? 16 : 20;
    final double radius = isDesktop ? 12 : 14;
    final IssuedCredentialReset reset = widget.reset;
    final Duration validFor = reset.expiresAt.difference(DateTime.now());
    final TextStyle hintStyle = TextStyle(
      fontSize: isDesktop ? 12 : 13.5,
      height: isDesktop ? 1.45 : 1.55,
      fontWeight: FontWeight.w500,
      color: AppColors.textMuted,
    );
    final Widget copy = AdminFlowButton(
      key: const ValueKey<String>('reset-copy-link'),
      label: _linkCopied
          ? AppStrings.inviteLinkCopied
          : isDesktop
          ? AppStrings.inviteCopyLink
          : AppStrings.inviteCopyShort,
      onPressed: _copy,
      isSecondary: true,
      isDesktop: isDesktop,
    );
    final Widget done = AdminFlowButton(
      key: const ValueKey<String>('reset-done'),
      label: AppStrings.inviteDone,
      onPressed: widget.onClose,
      isSecondary: !isDesktop,
      isDesktop: isDesktop,
    );
    final Widget lead = Text(
      AppStrings.resetLinkLead(widget.name, validFor),
      style: hintStyle,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (isDesktop)
          const Text(
            AppStrings.adminUserResetPassword,
            style: TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.w800,
              letterSpacing: -0.6,
              color: AppColors.textPrimary,
            ),
          )
        else
          PageHeader(
            title: AppStrings.adminUserResetPassword,
            small: true,
            onBack: widget.onClose,
          ),
        SizedBox(height: isDesktop ? 16 : 20),
        AdminFlowBanner(
          AppStrings.resetLinkNote(widget.name),
          radius: radius,
          isWarning: true,
        ),
        SizedBox(height: gap),
        Container(
          key: const ValueKey<String>('reset-link'),
          padding: EdgeInsets.symmetric(
            horizontal: isDesktop ? 18 : 16,
            vertical: 16,
          ),
          decoration: BoxDecoration(
            color: isDesktop ? AppColors.app : AppColors.surface,
            borderRadius: BorderRadius.circular(isDesktop ? 14 : 18),
            border: Border.all(color: AppColors.tint(AppColors.blueLight, 0.5)),
          ),
          child: SelectableText(
            reset.link,
            style: TextStyle(
              fontFamily: 'Consolas',
              fontFamilyFallback: const <String>['monospace'],
              fontWeight: FontWeight.w600,
              height: 1.5,
              color: AppColors.blueLight,
              fontSize: isDesktop ? 14 : 13,
            ),
          ),
        ),
        SizedBox(height: gap),
        if (!isDesktop) ...<Widget>[
          Row(
            children: <Widget>[
              Expanded(child: copy),
              const SizedBox(width: 10),
              Expanded(
                child: AdminFlowButton(
                  key: const ValueKey<String>('reset-share'),
                  label: AppStrings.inviteShare,
                  onPressed: _share,
                  isDesktop: false,
                ),
              ),
            ],
          ),
          if (_errorMessage != null) ...<Widget>[
            SizedBox(height: gap),
            AdminFlowBanner(_errorMessage!, radius: radius),
          ],
          SizedBox(height: gap),
        ],
        lead,
        if (!reset.linkUsesPublicUrl) ...<Widget>[
          const SizedBox(height: 8),
          Text(
            AppStrings.inviteLocalAddressHint(_addressOf(reset.link)),
            style: hintStyle,
          ),
        ],
        SizedBox(height: gap),
        if (isDesktop)
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: <Widget>[copy, const SizedBox(width: 10), done],
          )
        else
          done,
      ],
    );
  }
}
