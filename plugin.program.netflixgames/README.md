# Netflix Games (unofficial)

Plays the cloud games of Netflix in Kodi on Linux, without a web browser.

- Lists the cloud games of your Netflix profile, the ones played lately first, with the number of players
- *About this game* in the context menu: description, controllers, rating, achievements; and *Trailers*
- Plays them inside of Kodi, in its own game player
- Connects again when the network drops for a moment
- Keyboard, mouse, gamepad and remote for the games that accept them, a phone as controller for the others (QR code)
- Uses the login of the Netflix add-on (`plugin.video.netflix`) and changes nothing in it

## Requirements

- The Netflix add-on of this repository. Kodi installs it together with this one, and Netflix Games asks you to sign in
  when nobody is: there is one login for both
- Linux on x86_64 or arm64, with Kodi's *Libretro Compatibility* add-on (`game.libretro`)

It does not work on Android, Windows or macOS.

## Controls

| | Keyboard | Remote | Gamepad |
|---|---|---|---|
| Move, choose | Arrows, Enter | Arrows, Select | D-pad or left stick, A |
| Pointer | Mouse, with its buttons and wheel | | |
| Back in the game | Esc | Yellow | B |
| Game menu of Kodi (exit) | F10 | Back or Menu | Select + X |
| Code for a phone, show or hide | F9 | Red or Info | |
| Type a text with the keyboard of Kodi | F8 | Green | |

A game left alone closes after about ten minutes, as on the website. While a game is played the add-on uses its own key
map (`keymaps/zz_netflixgames.xml` in the profile of Kodi), it is removed at the end.

## Something does not work?

*Test connection* in the settings of the add-on checks the player, the login, the list of games and the connection to
Netflix, and a real game when you choose it. The report has no private data, add it to a bug report.

## Good to know

Netflix supports its games only in its own apps and in some browsers. This add-on can stop working at any time,
and using it is at your own risk. Tokens are passed to the player through a pipe and are never saved or logged.

The sources of the game core and its helper are in [tools/netflixgames-core](../tools/netflixgames-core).
