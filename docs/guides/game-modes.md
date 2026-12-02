# Game modes

Custom matches against the AI with your own rules. Players find them in the game's own menus: **Play > Solo Play >
Game Modes** shows a tile for every installed mode (its name, the first sentence of its description and its tile art).
Picking one opens the game's deck picker with the mode's name as its title; **Play** starts the match. A mode whose AI
difficulty is "chosen" asks for the difficulty first, on the game's own difficulty screen. Back (or Esc) returns to the
mode list. More modes than fit on the screen are paged with a **More** tile. (The Game Modes screen comes with TESL:
Everlasting 1.0.8; older versions offer the same modes in F10 > Practice mode, then Play > Practice.)

## What you can set (Game modes page)
- **Lanes:** any of 48 playable lane types (Field, Shadow, Plunder, Windy, Smelting, ...) per lane, with options where a
  lane has them (for example `Plunder:4`); shuffle lanes.
- **Per side** (player / opponent): health, starting magicka, runes, deck (a mod or original deck, the player's choice,
  or random), starting cards in hand or in a lane.
- **Match:** who goes first, cards drawn per turn, magicka per turn, no-mulligan, board, music.
- **Reward:** gold for a win.
- **Opponent:** any AI opponent (see [AI opponents](ai-opponents.md)).
- **Tile art:** a picture for the mode's tile (any size; Forge crops it square, and the tile's title bar covers the bottom
  fifth). The tile's icon is the game's difficulty icon for the mode's AI difficulty.

## Command line
```
tesl mode lanes
tesl mode save --mod my-mod --name "Laying Siege" --description "Loot and wind. Both sides start at 25." --lane Plunder:4 --lane Windy --player-health 25 --player-magicka 3 --player-card "lane1:Fiery Imp" --opponent-deck random --draw-per-turn 1 --reward-gold 50 --image siege.png
```
(MCP: `mode_options`, `save_mode`.)

## Tips
- Test small changes one at a time; **Play test** (or `.offline-user-data\mod-report.json` in the game folder) lists any skipped settings.
- Modes are gameplay content: offline against the AI only.
