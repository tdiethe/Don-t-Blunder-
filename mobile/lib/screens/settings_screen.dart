import 'package:flutter/material.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:url_launcher/url_launcher.dart';

import '../api.dart';
import '../chess.dart';
import '../config.dart';
import '../pieces.dart';
import '../prefs.dart';
import '../widgets/board.dart';
import 'connection_screen.dart';

class SettingsScreen extends StatelessWidget {
  final Api api;
  final Prefs prefs;
  const SettingsScreen({super.key, required this.api, required this.prefs});

  void _open(String path) => launchUrl(Uri.parse('${api.base}$path'));

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Settings')),
      body: ListenableBuilder(
        listenable: prefs,
        builder: (context, _) => ListView(padding: const EdgeInsets.all(12), children: [
          SizedBox(
            height: 160,
            child: Center(
              child: SizedBox(
                width: 160,
                child: Board(
                  position: Position.fromFen('r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3'),
                  pieces: prefs.pieces,
                  theme: prefs.board,
                  lastMove: 'b8c6',
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Text('Board', style: t.titleMedium),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final b in boardThemes)
              ChoiceChip(
                selected: prefs.board.key == b.key,
                onSelected: (_) => prefs.setBoard(b.key),
                avatar: Row(mainAxisSize: MainAxisSize.min, children: [
                  Container(width: 9, height: 18, color: b.light),
                  Container(width: 9, height: 18, color: b.dark),
                ]),
                label: Text(b.name),
              ),
          ]),
          const SizedBox(height: 16),
          Text('Pieces', style: t.titleMedium),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final s in pieceSets)
              ChoiceChip(
                selected: prefs.pieces.key == s.key,
                onSelected: (_) => prefs.setPieces(s.key),
                avatar: SvgPicture.asset(s.asset('wN')),
                label: Text(s.name),
              ),
          ]),
          const SizedBox(height: 16),
          Text('Clock', style: t.titleMedium),
          for (final e in clockModes.entries)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(prefs.clock == e.key ? Icons.radio_button_checked : Icons.radio_button_unchecked),
              title: Text(e.value),
              onTap: () => prefs.setClock(e.key),
            ),
          const Divider(height: 32),
          ListTile(title: const Text('About'), onTap: () => _open('/about')),
          ListTile(title: const Text("What's new"), onTap: () => _open('/changelog')),
          ListTile(title: const Text('Suggestions'), onTap: () => _open('/feedback')),
          if (showDonate) ListTile(title: const Text('Donate'), onTap: () => _open('/donate')),
          ListTile(title: const Text('Privacy'), onTap: () => _open('/privacy')),
          ListTile(title: const Text('Terms'), onTap: () => _open('/terms')),
          ListTile(
            title: const Text('Connection test'),
            subtitle: const Text("If puzzles won't load"),
            onTap: () => Navigator.push(
                context, MaterialPageRoute(builder: (_) => ConnectionScreen(base: api.base))),
          ),
          ListTile(
            title: const Text('Licences'),
            onTap: () => showLicensePage(context: context, applicationName: "Don't Blunder??"),
          ),
        ]),
      ),
    );
  }
}
