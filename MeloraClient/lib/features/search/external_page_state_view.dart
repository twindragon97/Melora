/// Pantalla completa centrada para un estado sin contenido de las páginas
/// externas (artista, género y álbum).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';

class ExternalPageStateView extends ConsumerWidget {
  const ExternalPageStateView({required this.builder, super.key});

  final Widget Function(MeloraShell shell) builder;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(child: builder(ref.watch(meloraShellProvider))),
    );
  }
}
