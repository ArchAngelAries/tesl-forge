# Menus and titles

Your mod can appear in the game's own menus, with its own screens, and can give players titles to wear. Everything is drawn
with the game's own tiles, windows and badges, and Back works as everywhere in the game. Both need TESL: Everlasting 1.0.8
or later. Older versions ignore menus and titles and still load the rest of the mod.

## Menus

- **Entry:** a tile in a game menu. Today the menu is **Play > Solo Play**, beside Story, Practice and Arena. An entry
  opens one of your screens, the Game Modes list, or one game mode at once.
- **Screen:** a title and its tiles. A tile opens another of your screens, the Game Modes list, or a game mode (the game's
  own deck picker comes next). A tile with a **locked text** shows that text instead of opening, for example "Unlocks
  after chapter 1".
- Back on a screen opened from another screen returns to that screen, then to Solo Play.
- When there are more tiles than fit on the screen, a **More** tile pages through the rest.
- Tile art is optional. A square picture works best; Forge crops it to the tile.

You don't need menus for game modes: every mode already has a tile in **Play > Solo Play > Game Modes**.

### In the app (Menus page)

1. Create a screen and add tiles to it. For each tile, choose what it opens and, if you like, add art and a locked text.
2. Add an entry that opens your screen.
3. Turn the mod on and start the offline game.

The ↑ button moves a tile earlier on its screen.

### Command line

```
tesl menu screen --mod my-mod --title "Challenges"
tesl menu tile --mod my-mod --screen challenges --title "Skyrim Brawl" --subtitle "Loot and wind" --action mode:my-mod/skyrim-brawl
tesl menu tile --mod my-mod --screen challenges --title "Next week" --action modes --locked "Unlocks next week"
tesl menu entry --mod my-mod --title "Challenges" --subtitle "Hand-made fights" --screen challenges
tesl menu list --mod my-mod
```

Forge refuses a tile or entry that would not work in the game: a missing screen, a game mode that isn't installed, a tile
that opens its own screen, or a menu the game doesn't have. Validation lists anything that breaks later, such as a tile
whose screen was removed.

## Titles

A title is worn after the player's name, for example "the Wanderer". Titles are listed in
the profile's Titles tab with the game's rarity badges (Common, Rare, Epic, Legendary).

- **Starting:** every player owns it from the start.
- **Others:** earned from your mod's rewards, using the reward entry `title:<name>` in a story choice, a game mode's win or
  a pack.
- **Hidden:** listed only once earned.

In the app, use the Titles page. On the command line:
`tesl title save --mod my-mod --name "the Wanderer" --description "Walk every road" --rarity Epic`.
