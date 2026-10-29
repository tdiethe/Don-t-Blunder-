# Piece artwork

The piece sets aren't covered by this repository's Apache-2.0 licence. Each keeps its
own licence, as listed below. All of them come from lichess' repository
([lila/public/piece](https://github.com/lichess-org/lila/tree/master/public/piece);
licences per lichess' [COPYING.md](https://github.com/lichess-org/lila/blob/master/COPYING.md)).
They're used unmodified.

| Set | Where | Artist | Licence |
|---|---|---|---|
| cburnett (default) | embedded in `dontblunder/static/pieces.js` (from the `chessground` 9.1.1 npm package) | [Colin M.L. Burnett](https://en.wikipedia.org/wiki/User:Cburnett) | [GPLv2+](https://www.gnu.org/licenses/gpl-2.0.txt) |
| merida | `dontblunder/static/pieces/merida/` | Armando Hernandez Marroquin | [GPLv2+](https://www.gnu.org/licenses/gpl-2.0.txt) |
| chessnut | `dontblunder/static/pieces/chessnut/` | [Alexis Luengas](https://github.com/LexLuengas/chessnut-pieces) | Apache 2.0 (`LICENSE.txt` alongside) |
| fantasy, celtic, spatial | `dontblunder/static/pieces/<set>/` | [Maurizio Monge](https://github.com/maurimo/chess-art) | MIT (`LICENSE.txt` alongside) |
| papercut | `dontblunder/static/pieces/papercut/` | [Nikolay Anzarov](https://nikoichu.itch.io/) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

The site credits them on the About page (`/about#credits`).

The GPL sets (cburnett, merida) are copyleft. Serving them from a web app is fine.
Before shipping them in a closed-source app binary, check the terms or leave them out.

**Not included, on purpose:** lichess' many sets licensed CC BY-NC-SA (non-commercial),
because the site accepts donations. Also left out are sets that are AGPL, or only
"freeware" or "personal use" with unclear terms. Check the licence before adding a set.
