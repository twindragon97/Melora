/// Crear una invitación y enseñar el enlace una sola vez, M24a-3 C2: móvil 02 /
/// 02b (página) y escritorio D02 / D02b / D02c (diálogo) de
/// `docs/design/m24a-*.html`.
///
/// El código y el enlace viven solo en el estado de [InviteUserFlow]: no hay
/// proveedor ni ruta que los conserve, así que al salir del resultado no se
/// pueden volver a ver (el servidor tampoco los da otra vez).
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_invitations_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_users.dart';
import '../../state/link_sharer.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import 'admin_invitation_detail.dart'
    show invitationRoleColor, invitationRoleLabel;

const List<int> _expiryDays = <int>[1, 7, 30];
const int _defaultExpiryDays = 7;

/// «Invite a user»: al final de la lista en móvil (marco 01) y en la cabecera
/// en escritorio (D01). Quien lo pone decide si hay permiso.
class InviteLauncherButton extends ConsumerWidget {
  const InviteLauncherButton({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    return AdminFlowButton(
      key: const ValueKey<String>('invite-open'),
      label: AppStrings.inviteCreateButton,
      isDesktop: isDesktop,
      onPressed: () => isDesktop
          ? showInviteUserDialog(context)
          : context.push(Routes.adminInviteNew),
    );
  }
}

/// Página móvil (02 / 02b).
class InviteUserScreen extends StatelessWidget {
  const InviteUserScreen({super.key});

  @override
  Widget build(BuildContext context) {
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
            InviteUserFlow(
              onClose: () {
                if (context.canPop()) {
                  context.pop();
                }
              },
            ),
          ],
        ),
      ),
    );
  }
}

/// Diálogo de escritorio (D02 / D02b / D02c). No se cierra tocando fuera: con
/// el enlace en pantalla sería perderlo sin querer.
Future<void> showInviteUserDialog(BuildContext context) {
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
                border: Border.all(color: AppColors.cardBorder),
              ),
              child: SingleChildScrollView(
                child: InviteUserFlow(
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

/// Formulario y, tras el `201`, el resultado. Una sola vida: si se cierra, el
/// siguiente que se abre empieza en el formulario.
class InviteUserFlow extends ConsumerStatefulWidget {
  const InviteUserFlow({required this.onClose, super.key});

  final VoidCallback onClose;

  @override
  ConsumerState<InviteUserFlow> createState() => _InviteUserFlowState();
}

class _InviteUserFlowState extends ConsumerState<InviteUserFlow> {
  Role _role = Role.listener;
  int _days = _defaultExpiryDays;
  bool _isCreating = false;

  /// Aviso persistente del último intento fallido; sigue hasta el siguiente.
  String? _errorMessage;
  CreatedInvitation? _created;
  int _createdDays = _defaultExpiryDays;
  bool _linkCopied = false;
  bool _isSharing = false;

  Future<void> _create() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (_isCreating) {
      return;
    }
    if (baseUrl == null) {
      setState(() => _errorMessage = AppStrings.inviteErrorFailed);
      return;
    }
    setState(() {
      _isCreating = true;
      _errorMessage = null;
    });
    // `ref` no sirve con el widget desmontado; el contenedor sí, y la lista
    // tiene que refrescarse siempre que el servidor creó la invitación.
    final ProviderContainer container = ProviderScope.containerOf(
      context,
      listen: false,
    );
    final CreateInvitationResult result = await ref
        .read(adminInvitationsRepositoryProvider)
        .create(
          baseUrl: baseUrl,
          role: _role,
          expiresInDays: _days,
          clientBaseUrl: baseUrl,
        );
    if (result is InvitationCreated) {
      container.invalidate(adminInvitationsProvider);
    }
    // La flecha de la cabecera, el botón «Cancel» y `PopScope` impiden cerrar
    // con la petición en vuelo; queda el desmontaje desde fuera (p. ej. cerrar
    // sesión), por eso se comprueba.
    if (!mounted) {
      return;
    }
    switch (result) {
      case InvitationCreated(:final CreatedInvitation invitation):
        setState(() {
          _isCreating = false;
          _created = invitation;
          _createdDays = _days;
        });
      case InvitationBaseUrlInvalid():
        _fail(AppStrings.inviteErrorBaseUrl);
      case InvitationRoleNotOfferable():
        _fail(AppStrings.inviteErrorRoleNotOfferable);
      case InvitationJournalUnavailable():
        _fail(AppStrings.inviteErrorUnavailable);
      case InvitationCreateFailure():
        _fail(AppStrings.inviteErrorFailed);
    }
  }

  void _fail(String message) {
    setState(() {
      _isCreating = false;
      _errorMessage = message;
    });
  }

  Future<void> _copy(String text, String toast, {bool isLink = true}) async {
    await Clipboard.setData(ClipboardData(text: text));
    if (!mounted) {
      return;
    }
    ref.read(toastControllerProvider.notifier).show(toast);
    if (isLink) {
      setState(() {
        _linkCopied = true;
        // El aviso de Share decía «cópialo en su lugar»: ya está resuelto.
        if (_errorMessage == AppStrings.inviteShareFailed) {
          _errorMessage = null;
        }
      });
    }
  }

  Future<void> _share(String link) async {
    // En Android una segunda llamada no falla: abre otra hoja apilada.
    if (_isSharing) {
      return;
    }
    _isSharing = true;
    setState(() => _errorMessage = null);
    try {
      await ref.read(linkSharerProvider)(link);
    } on Object {
      // Nunca se registra el enlace: es un secreto de un solo uso.
      if (mounted) {
        setState(() => _errorMessage = AppStrings.inviteShareFailed);
      }
    } finally {
      _isSharing = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final CreatedInvitation? created = _created;
    final String title = created == null
        ? AppStrings.inviteCreateButton
        : AppStrings.inviteCreatedTitle;
    final Widget body = created == null
        ? _form(isDesktop)
        : _result(created, isDesktop);
    return PopScope(
      canPop: !_isCreating,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          if (isDesktop)
            Text(
              title,
              style: AppTypography.sheetTitle.copyWith(
                fontSize: 20,
                letterSpacing: -0.6,
              ),
            )
          else
            // Con la petición en vuelo la flecha no hace nada, como «Cancel»
            // en escritorio; sin `onBack` haría `pop` y se saltaría `PopScope`.
            PageHeader(
              title: title,
              small: true,
              onBack: _isCreating ? () {} : null,
            ),
          SizedBox(height: isDesktop ? 16 : 20),
          body,
        ],
      ),
    );
  }

  Widget _form(bool isDesktop) {
    final double gap = isDesktop ? 16 : 20;
    // Un Admin no invita Admins: el servidor lo rechazaría con
    // `invitations.role_not_offerable`, así que ni se ofrece.
    final bool canOfferAdmin =
        ref.watch(sessionControllerProvider.select((s) => s.user?.role)) ==
        Role.owner;
    final Widget create = AdminFlowButton(
      key: const ValueKey<String>('invite-create'),
      label: _isCreating
          ? AppStrings.inviteSubmitting
          : AppStrings.inviteSubmit,
      onPressed: _create,
      isDesktop: isDesktop,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        const Text(AppStrings.inviteFormLead, style: _leadStyle),
        SizedBox(height: gap),
        _Group(
          label: AppStrings.inviteRoleLabel,
          isDesktop: isDesktop,
          children: <Widget>[
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: <Widget>[
                _Chip(
                  key: const ValueKey<String>('invite-role-user'),
                  label: AppStrings.inviteRoleUser,
                  isOn: _role == Role.listener,
                  isDesktop: isDesktop,
                  onTap: () => setState(() => _role = Role.listener),
                ),
                if (canOfferAdmin)
                  _Chip(
                    key: const ValueKey<String>('invite-role-admin'),
                    label: AppStrings.inviteRoleAdmin,
                    isOn: _role == Role.admin,
                    isDesktop: isDesktop,
                    onTap: () => setState(() => _role = Role.admin),
                  ),
              ],
            ),
            Text(
              _role == Role.admin
                  ? AppStrings.inviteRoleAdminHint
                  : AppStrings.inviteRoleUserHint,
              style: _hintStyle,
            ),
          ],
        ),
        SizedBox(height: gap),
        _Group(
          label: AppStrings.inviteExpiryLabel,
          isDesktop: isDesktop,
          children: <Widget>[
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: <Widget>[
                for (final int days in _expiryDays)
                  _Chip(
                    key: ValueKey<String>('invite-expiry-$days'),
                    label: switch (days) {
                      1 => AppStrings.inviteExpiry24Hours,
                      7 => AppStrings.inviteExpiry7Days,
                      _ => AppStrings.inviteExpiry30Days,
                    },
                    isOn: _days == days,
                    isDesktop: isDesktop,
                    onTap: () => setState(() => _days = days),
                  ),
              ],
            ),
          ],
        ),
        if (_errorMessage != null) ...<Widget>[
          SizedBox(height: gap),
          AdminFlowBanner(_errorMessage!, radius: isDesktop ? 12 : 14),
        ],
        SizedBox(height: gap),
        if (isDesktop)
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: <Widget>[
              AdminFlowButton(
                key: const ValueKey<String>('invite-cancel'),
                label: AppStrings.inviteCancel,
                // Con la petición en vuelo cerrar perdería el enlace.
                onPressed: _isCreating ? () {} : widget.onClose,
                isSecondary: true,
                isDesktop: true,
              ),
              const SizedBox(width: 10),
              create,
            ],
          )
        else
          create,
      ],
    );
  }

  Widget _result(CreatedInvitation created, bool isDesktop) {
    final double gap = isDesktop ? 16 : 20;
    final double radius = isDesktop ? 12 : 14;
    final String? address = created.linkUsesPublicUrl
        ? null
        : linkAddressOf(created.link);
    final String copyLabel = _linkCopied
        ? AppStrings.inviteLinkCopied
        : isDesktop
        ? AppStrings.inviteCopyLink
        : AppStrings.inviteCopyShort;
    final Widget copy = AdminFlowButton(
      key: const ValueKey<String>('invite-copy-link'),
      label: copyLabel,
      onPressed: () => _copy(created.link, AppStrings.inviteLinkCopied),
      isSecondary: true,
      isDesktop: isDesktop,
    );
    // Marco 02b: dos botones a la misma anchura, «Copy» secundario y «Share»
    // principal. Escritorio no tiene Share.
    final Widget share = AdminFlowButton(
      key: const ValueKey<String>('invite-share'),
      label: AppStrings.inviteShare,
      onPressed: () => _share(created.link),
      isDesktop: false,
    );
    final Widget done = AdminFlowButton(
      key: const ValueKey<String>('invite-done'),
      label: AppStrings.inviteDone,
      onPressed: widget.onClose,
      isSecondary: !isDesktop,
      isDesktop: isDesktop,
    );
    final Widget hint = Text(
      address == null
          ? AppStrings.inviteRevokeHint
          : AppStrings.inviteLocalAddressHint(address),
      style: isDesktop ? _hintStyle : _leadStyle,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        AdminFlowBanner(AppStrings.inviteShownOnce, radius: radius, isWarning: true),
        SizedBox(height: gap),
        Container(
          key: const ValueKey<String>('invite-link'),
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
            created.link,
            style: _monoStyle.copyWith(fontSize: isDesktop ? 14 : 13),
          ),
        ),
        if (isDesktop && _errorMessage != null) ...<Widget>[
          SizedBox(height: gap),
          AdminFlowBanner(_errorMessage!, radius: radius),
        ],
        SizedBox(height: gap),
        if (!isDesktop) ...<Widget>[
          // Marco 02b: Copy/Share justo bajo el enlace; el error de Share
          // queda junto a la acción que lo causó.
          Row(
            children: <Widget>[
              Expanded(child: copy),
              const SizedBox(width: 10),
              Expanded(child: share),
            ],
          ),
          if (_errorMessage != null) ...<Widget>[
            SizedBox(height: gap),
            AdminFlowBanner(_errorMessage!, radius: radius),
          ],
          SizedBox(height: gap),
        ],
        if (isDesktop) ...<Widget>[
          _CodeRow(
            code: created.code,
            onCopy: () =>
                _copy(created.code, AppStrings.inviteCodeCopied, isLink: false),
          ),
          SizedBox(height: gap),
          if (address != null) ...<Widget>[hint, SizedBox(height: gap)],
        ],
        _SummaryCard(
          role: created.role,
          expires: AppStrings.inviteExpiresSingleUse(_createdDays),
          radius: isDesktop ? 16 : 18,
        ),
        SizedBox(height: gap),
        if (!isDesktop || address == null) hint,
        if (!isDesktop || address == null) SizedBox(height: gap),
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

/// «10.0.2.2:8000»: host y puerto del enlace, sin esquema ni ruta. `null` si
/// el enlace no se puede leer o no tiene host: `build` no debe lanzar por un
/// enlace mal formado, sólo omitir la nota.
String? linkAddressOf(String link) {
  final Uri? uri = Uri.tryParse(link);
  if (uri == null || uri.host.isEmpty) {
    return null;
  }
  return uri.hasPort ? '${uri.host}:${uri.port}' : uri.host;
}

const TextStyle _leadStyle = TextStyle(
  fontSize: 13.5,
  height: 1.55,
  fontWeight: FontWeight.w500,
  color: AppColors.textMuted,
);
const TextStyle _hintStyle = TextStyle(
  fontSize: 12,
  height: 1.45,
  fontWeight: FontWeight.w500,
  color: AppColors.textMuted,
);
const TextStyle _monoStyle = TextStyle(
  fontFamily: 'Consolas',
  fontFamilyFallback: <String>['monospace'],
  fontWeight: FontWeight.w600,
  height: 1.5,
  color: AppColors.blueLight,
);

class _Group extends StatelessWidget {
  const _Group({
    required this.label,
    required this.children,
    required this.isDesktop,
  });

  final String label;
  final List<Widget> children;
  final bool isDesktop;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          label.toUpperCase(),
          style: AppTypography.overline.copyWith(color: AppColors.textFaint),
        ),
        for (final Widget child in children) ...<Widget>[
          SizedBox(height: isDesktop ? 10 : 9),
          child,
        ],
      ],
    );
  }
}

/// Opción de un grupo de chips. La elegida se distingue por el relleno azul, el
/// borde y `selected` para los lectores de pantalla.
class _Chip extends StatelessWidget {
  const _Chip({
    required this.label,
    required this.isOn,
    required this.isDesktop,
    required this.onTap,
    super.key,
  });

  final String label;
  final bool isOn;
  final bool isDesktop;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      selected: isOn,
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          padding: EdgeInsets.symmetric(
            horizontal: isDesktop ? 15 : 13,
            vertical: isDesktop ? 9 : 8,
          ),
          decoration: BoxDecoration(
            color: isOn
                ? AppColors.tint(AppColors.blue, 0.2)
                : AppColors.tint(Colors.white, 0.07),
            borderRadius: BorderRadius.circular(99),
            border: isOn
                ? Border.all(color: AppColors.tint(AppColors.blue, 0.5))
                : null,
          ),
          child: Text(
            label,
            style: TextStyle(
              fontSize: isDesktop ? 12.5 : 12,
              fontWeight: FontWeight.w700,
              color: isOn ? AppColors.blueLight : AppColors.textSecondary,
            ),
          ),
        ),
      ),
    );
  }
}

/// `.btn` de los marcos: 50 px a lo ancho en móvil, 44 px con su ancho en
/// escritorio.
class AdminFlowButton extends StatelessWidget {
  const AdminFlowButton({
    required this.label,
    required this.onPressed,
    required this.isDesktop,
    this.isSecondary = false,
    this.isBusy = false,
    super.key,
  });

  final String label;
  final VoidCallback onPressed;
  final bool isDesktop;
  final bool isSecondary;

  /// En vuelo: el botón ya no responde al toque y se atenúa; el primario
  /// muestra además una rueda junto a `label`, que debe ser el texto de la
  /// espera («Retrying…»).
  final bool isBusy;

  @override
  Widget build(BuildContext context) {
    final double radius = isDesktop ? 12 : 15;
    // Con reduceMotion no hay rueda: el texto de la espera ya la comunica.
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final Color textColor = isSecondary
        ? AppColors.textSecondary
        : Colors.white;
    return Semantics(
      button: true,
      enabled: !isBusy,
      child: GestureDetector(
        onTap: isBusy ? null : onPressed,
        child: Container(
          height: isDesktop ? 44 : 50,
          padding: isDesktop
              ? const EdgeInsets.symmetric(horizontal: 22)
              : EdgeInsets.zero,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            gradient: isSecondary ? null : AppGradients.cta,
            color: isSecondary && !isDesktop
                ? AppColors.tint(Colors.white, 0.07)
                : null,
            border: isSecondary && isDesktop
                ? Border.all(color: AppColors.tint(Colors.white, 0.12))
                : null,
            borderRadius: BorderRadius.circular(radius),
          ),
          child: Opacity(
            opacity: isBusy ? 0.6 : 1,
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                if (isBusy && !isSecondary && !reduceMotion) ...<Widget>[
                  SizedBox(
                    width: 14,
                    height: 14,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: textColor,
                    ),
                  ),
                  const SizedBox(width: 8),
                ],
                Text(
                  label,
                  style: AppTypography.button.copyWith(
                    fontSize: isDesktop ? 13.5 : 14,
                    color: textColor,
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

/// Aviso que no se va solo: ámbar para «se muestra una vez», rojo para un error.
class AdminFlowBanner extends StatelessWidget {
  const AdminFlowBanner(
    this.text, {
    required this.radius,
    this.isWarning = false,
    super.key,
  });

  final String text;
  final double radius;
  final bool isWarning;

  @override
  Widget build(BuildContext context) {
    final Color color = isWarning
        ? AppColors.warningLight
        : AppColors.errorLight;
    return Semantics(
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: isWarning
              ? AppColors.tint(AppColors.warning, 0.10)
              : AppColors.tint(AppColors.errorLight, 0.12),
          border: Border.all(
            color: isWarning
                ? AppColors.tint(AppColors.warning, 0.25)
                : AppColors.tint(AppColors.errorLight, 0.35),
          ),
          borderRadius: BorderRadius.circular(radius),
        ),
        child: Text(
          text,
          style: AppTypography.caption.copyWith(
            color: color,
            height: 1.5,
            fontSize: 12.5,
            fontWeight: isWarning ? FontWeight.w500 : FontWeight.w600,
          ),
        ),
      ),
    );
  }
}

/// Fila «Code» con «Copy code» de D02b / D02c.
class _CodeRow extends StatelessWidget {
  const _CodeRow({required this.code, required this.onCopy});

  final String code;
  final VoidCallback onCopy;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                AppStrings.inviteCodeLabel.toUpperCase(),
                style: const TextStyle(
                  fontSize: 10,
                  letterSpacing: 1.2,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textMuted,
                ),
              ),
              const SizedBox(height: 3),
              SelectableText(
                code,
                key: const ValueKey<String>('invite-code'),
                style: _monoStyle.copyWith(fontSize: 15, height: 1.2),
              ),
            ],
          ),
        ),
        const SizedBox(width: 10),
        Semantics(
          button: true,
          child: GestureDetector(
            key: const ValueKey<String>('invite-copy-code'),
            onTap: onCopy,
            child: Container(
              height: 34,
              padding: const EdgeInsets.symmetric(horizontal: 14),
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: AppColors.tint(Colors.white, 0.07),
                borderRadius: BorderRadius.circular(99),
              ),
              child: const Text(
                AppStrings.inviteCopyCode,
                style: TextStyle(
                  fontSize: 12,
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

/// Tarjeta «Role» / «Expires».
class _SummaryCard extends StatelessWidget {
  const _SummaryCard({
    required this.role,
    required this.expires,
    required this.radius,
  });

  final Role role;
  final String expires;
  final double radius;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(radius),
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(radius),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(
          children: <Widget>[
            Container(
              constraints: const BoxConstraints(minHeight: 58),
              padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
              child: Row(
                children: <Widget>[
                  Expanded(
                    child: Text(
                      AppStrings.inviteRoleLabel,
                      style: AppTypography.listTitle.copyWith(fontSize: 14),
                    ),
                  ),
                  Text(
                    invitationRoleLabel(role),
                    style: AppTypography.badge.copyWith(
                      fontSize: 10.5,
                      letterSpacing: 0,
                      color: invitationRoleColor(role),
                    ),
                  ),
                ],
              ),
            ),
            const Divider(height: 1, color: AppColors.rowDivider),
            Container(
              constraints: const BoxConstraints(minHeight: 58),
              padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
              alignment: Alignment.centerLeft,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    AppStrings.adminInviteExpires,
                    style: AppTypography.listTitle.copyWith(fontSize: 14),
                  ),
                  const SizedBox(height: 3),
                  Text(expires, style: AppTypography.listSubtitle),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
