import 'package:flutter/material.dart';

class PieceSet {
  final String key, name, by;
  const PieceSet(this.key, this.name, this.by);

  String asset(String code) => 'assets/pieces/$key/$code.svg';
}

/// The website's sets, less the GPL ones (cburnett, merida): copyleft artwork
/// can't go in an App Store binary (see pieces/README.md). Credited in Licences.
const pieceSets = [
  PieceSet('chessnut', 'Chessnut', 'Alexis Luengas'),
  PieceSet('fantasy', 'Fantasy', 'Maurizio Monge'),
  PieceSet('celtic', 'Celtic', 'Maurizio Monge'),
  PieceSet('spatial', 'Spatial', 'Maurizio Monge'),
  PieceSet('papercut', 'Papercut', 'Nikolay Anzarov'),
];

class BoardTheme {
  final String key, name;
  final Color light, dark;
  const BoardTheme(this.key, this.name, this.light, this.dark);
}

const boardThemes = [
  BoardTheme('green', 'Green', Color(0xFFE8ECD0), Color(0xFF7A945A)),
  BoardTheme('brown', 'Brown', Color(0xFFF0D9B5), Color(0xFFB58863)),
  BoardTheme('blue', 'Blue', Color(0xFFDEE3E6), Color(0xFF8CA2AD)),
  BoardTheme('grey', 'Grey', Color(0xFFDCDCDC), Color(0xFFA2A2A2)),
  BoardTheme('purple', 'Purple', Color(0xFFE3DCEF), Color(0xFF9078B6)),
  BoardTheme('wood', 'Wood', Color(0xFFECD2A4), Color(0xFFA9713F)),
  BoardTheme('coral', 'Coral', Color(0xFFF3E6D4), Color(0xFFD4876A)),
  BoardTheme('ice', 'Ice', Color(0xFFE4EEF5), Color(0xFF89A9C4)),
];

PieceSet pieceSetFor(String? key) =>
    pieceSets.firstWhere((s) => s.key == key, orElse: () => pieceSets.first);

BoardTheme boardThemeFor(String? key) =>
    boardThemes.firstWhere((t) => t.key == key, orElse: () => boardThemes.first);
