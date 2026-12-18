# Changelog

## 1.0.10 — fixes for abilities taken from other cards

- **Hannibal Traven's learned actions on older cards:** a card made before Forge 1.0.9 with Hannibal Traven's abilities
  now gets the learned-actions text when its mod is opened in Forge, or when the card is saved. You no longer have to
  remove an ability and add it again. Its rules and its text stay as they are. `check` lists such cards.
- **Counters start where the original starts:** an ability that counts, such as College of Winterhold's (it starts at
  1 and goes up with each use), now starts at the original's value on a card that takes it. Before, the count began
  one lower. A card made with an earlier Forge gets it when you open it with Edit and save; `check` lists such cards.
- **Activated abilities can be used:** a card that takes an activated ability (Dark Rift, College of Winterhold and the
  other supports with "Activate:") gets that card's uses, so the game lets you activate it. On a support it gets the
  same uses per turn and in all. On a creature or an item it gets only the uses per turn, because the game removes a
  card once its total uses are spent. A support is the reliable place for an activated ability: on a creature the game
  may start an attack instead when it is clicked. The builder notes this when you save.
- **One sentence per card in the preview:** with several abilities taken from one card (all four of Hannibal Traven's,
  say), the builder's preview and the saved text show that card's sentence once, with every changed number in it.
- **Checksums:** SHA256SUMS.txt lists every download, the zipped installer too, with line ends that `sha256sum -c`
  reads on any system.

## 1.0.9 — premium looks, story backgrounds, your own attributes and creature types

- **Premium looks for your cards:** premium copies of your cards can move like the original premium cards. In the
  Cards page, **Premium** opens a card's premium look: pick a preset (an original card's look; the list holds only
  names that load in the game, grouped by effect), import a mask painted over your art (red ripples the art, green
  glows, blue drifts an overlay, alpha adds light and sparkles) with a guide that shows the part of the art a card
  shows, set the speed, ripple, glow and light, and import your own moving pictures in place of the preset's. The
  preview there is approximate; the game shows the real look. Also `tesl card premium`, `tesl card premium-presets`
  and the agent tools `card_premium` and `premium_presets`. `check` reports a preset that would not load, a missing
  mask and malformed values. Needs TESL: Everlasting 1.0.11 or later; older versions show the normal face.
- **Your own story backgrounds:** a story can show your own picture behind its episode screen. In the story
  editor, **Your own episode screen picture** shows it at the game's 16:9 screen shape; Forge cuts other shapes to
  fit, from the middle, says how much was cut, and saves it at 1920 x 1080. Remove or Undo goes back to the original
  art. **Where it goes:** fill the whole screen, or go behind the story's panel, where the original story's parchment
  and effects stay and only their far background is your picture (a story without episode screen art always fills
  the screen). Also `tesl story background` (`--place`) and the agent tool `story_background`. Needs TESL: Everlasting
  1.0.11 or later; older versions show the original art.
- **Hannibal Traven's learned actions:** a card that takes Hannibal Traven's abilities (or his rules) now also shows
  the actions it has learned, as the original does.
- **Counts in conditions:** where an ability waits for a count, such as Namira's Shrine's "if you played four cards
  this turn", the count is now a value you can change in the card builder, like the ability's other numbers. The
  card text follows it, written out in words where the original uses words.
- **Your own attributes and creature types:** a new or edited card can have its own attributes (one, two or three of
  the five, or none for a neutral card) and, for a creature, up to two creature types of the game's own, instead of
  the template's. Animal, Undead and the targets of monster hunters come with a type as on the original cards. Deck
  building counts the attributes you choose. In the card builder, with `--attributes` and `--types` on
  `tesl card new` or `--set attributes=...` and `--set types=...` on `tesl mod edit`, and in the agent tools.
- **Cards name themselves:** a new card that keeps its template's text (or takes another card's rules and text) now
  names itself where that text named the other card ("When Twin Hunter attacks", not "When Fiery Imp attacks"). Where
  the rules use that other card itself, its name stays and a note says so. Cards made earlier: `check` lists them, and
  opening one with Edit and saving it fixes its text; text you wrote yourself is never changed.
- **Game folders entered another way:** a game folder entered in Settings as its "The Elder Scrolls Legends_Data" folder,
  a folder inside it or the game's .exe, under Extra game folders or Extra Steam folders, is now used as that game
  folder, also in settings saved earlier. Save says for each folder what Forge found there (a game with TESL:
  Everlasting, a game without it, or no game), and when card data is missing Forge names every game folder it looked in.
- **Command line help:** `tesl card --help` shows the reframe command's help as text again.

## 1.0.8 — mods stay inside their own folder

- **Mods stay inside their own folder:** a file path in a mod that is absolute (such as `C:/...`) or climbs out with
  `..`, and a link or junction in a mod's folder, are now refused when you install the mod, listed as errors by the
  check, and stop an export, with the file and field named. Forge no longer reads, copies, overwrites or moves a file
  outside the mod because the mod named it. Removing something from one mod only ever moves that mod's own files.
  A mod you already have that names such a file still opens, and its check lists each one. To repair it, give the
  track a new file or the card back a new picture (they go inside the mod), or remove the item: Forge takes out the
  mod's entry and leaves the file where it is, and says so.
- **An item's ability on a creature:** a creature or support that takes an item's ability (such as Staff of
  Sparks' "When the wielder attacks...") now uses it itself: the wielder is your card, and the text names your card
  without the item's stat line. Forge reminds you that the item's +power/+health isn't part of the ability. An item
  ability that only works on an item (When equipped, an item's Last Gasp and similar) is refused with a note that
  says why, instead of making a card that does nothing.
- **Rules kept as card settings:** some rules are settings of the card rather than abilities, such as Serpentine
  Stalker's "may move to attack creatures in the other lane". Borrowing a card's rules now brings these settings
  too, and taking Serpentine Stalker's lane move (or an Exalt ability) brings the setting it needs. Forge tells you
  each setting it adds or removes. Saving a card never takes a setting away; one goes only when you change where
  the card's rules come from and it came with the old rules.
- **Card art on the board:** with TESL: Everlasting 1.0.10 or later, a creature on the board no longer shows the top
  row of its picture stretched; the game fits the board view by itself. Cards look the same in the hand as before.
  For an older Everlasting, `tesl card reframe --mod <mod> --apply` moves the art of cards with Forge's standard frame
  so the board shows no stretched row; in the hand their art then sits a little lower and looks about 8% larger.
  `tesl card restore-frames` or Undo puts them back (also as agent tools).
- **Earlier Swiftclaw cards:** cards made before 1.0.7 by borrowing Tenmar Swiftclaw's rules still attack once.
  To give one its second attack, open it with Edit and add Swiftclaw's abilities again in the card builder, with
  "Attacks each turn".

## 1.0.7 — extra attacks and cards that name themselves

- **Extra attacks:** taking an ability from Tenmar Swiftclaw (or borrowing its rules) now also brings its extra attack,
  so your card can attack twice each turn. It shows as "Attacks each turn" among the abilities you can add, and you can
  change the number. Actions, items and supports never get one.
- **This card:** where an ability names a card, such as the creature Brassilisk summons, you can now pick **This card**:
  the card you're making, even before it's saved. Your card then summons (or otherwise uses) a copy of itself, and its
  text names it. Edit keeps the choice.
- **Fewer needless checks:** when you pick **This card** and the text already names your card, Forge no longer asks you
  to update the card text. Picking any other card still asks you to check the text.

## 1.0.6 — card pictures on a first start, clearer uninstalled mods, safer uninstall

- **Card pictures on a first start:** when the Cards page loads many card pictures at once on a new data folder, every
  picture now loads the first time. Before, a few answered with an error once and only showed after a reload.
- **Uninstalled mods** shows each copy's version. Copies of one mod uninstalled in the same minute also show the
  seconds, and copies that would still look alike are numbered, so you can tell which one to restore or delete.
- **Copies kept by earlier versions:** when Forge 1.0.4 or earlier replaced a mod, it kept the old copy in a hidden
  folder. Those copies now show under Uninstalled mods ("kept by an earlier version of Forge"), where you can restore or
  delete them like any uninstalled mod.
- **Borrowing rules and a keyword at once:** a card that borrows another card's rules and gets a keyword such as
  Ignores Guards in the same step now gets the keyword's sentence in its text too (new cards, Edit, and Edit's "Use
  the template's rules as they are"). Text you write yourself is kept as written.
- **Uninstalling with a linked data folder:** if Documents\TESL Forge is a link or junction to another folder, the
  uninstaller no longer offers to remove your mods and settings, and leaves the folder and what it points to alone.

## 1.0.5 — original card pictures, safer keyword changes, full card editing

- **Original pictures in the Windows app:** pictures from the game, such as original card art, now load without
  game-audio support.
- **Changing keywords keeps the rest of the card:** a card keeps its rules (its template's, borrowed from another card, or
  its own abilities) and its text. Only the sentence of a keyword you turn on or off, such as "Ignores Guards.", is added
  or removed. This also applies to changed original cards, the command line, and new cards that keep their template's rules.
- **Edit opens the card builder:** a card's Edit button now reopens the full builder with its keywords, abilities and
  their numbers, so you can change any of them later. The short dialog is still there as Details.
- **Load order:** the Open button no longer covers Export on an enabled mod's row.
- **Missing card data:** if TESL: Everlasting's card data isn't in the chosen game folder, Forge now says where it
  looked and what to do: install TESL: Everlasting in that game folder, or add a game folder that has it under
  Settings > Extra game folders.
- **More than one game folder:** Forge now uses the game folder that has TESL: Everlasting when you have more than one.
  A change in Settings takes effect when you press Save, without a restart.
- **Browse for game folders:** Settings has a Browse button for Extra game folders and Extra Steam folders. Typing
  a folder still works.
- **Delete a mod permanently:** on Load order, uninstalled mods and installed mods that are off have "Delete
  permanently". It asks first and can't be undone (also `tesl mod delete` and the agent tools).
- **Unsaved changes:** the banner names the page and the fields that would change, and Restore takes you to them.
  Unsaved changes for a page or mod that no longer exists are dropped.
- **The mods list on the left** now updates right away when you install, enable, turn off or delete a mod on Load
  order.
- **Installing a mod that's already there** no longer leaves two copies. The same files: nothing changes. A different
  copy replaces the installed one, which stays enabled or off as it was; the old copy goes to Uninstalled mods, where you
  can restore or delete it. The same files as an uninstalled copy bring that copy back.
- **A mod Forge can't fully check** is installed and shown in the mods list with a note about its problems. Before, the
  install reported an error although the mod had been installed, and the list didn't show it until a restart.
- **Uninstalled mods** shows when each copy was uninstalled and labels an older copy of a mod that is installed again;
  installing a mod tells you when such an older copy is still kept there.
- **Uninstalling TESL Forge** now asks whether to also remove your mods and settings (Documents\TESL Forge). No, which
  keeps them, is the default.
- **The welcome tour shows only once:** the app now keeps the same local address between launches, so the tour, your
  theme and your text size are remembered.

## 1.0.4 — your mod in the game's own menus, better card building

Needs TESL: Everlasting 1.0.8 for the new in-game pieces (game modes in the menu, menus, titles, set icons). Older
versions ignore those parts and still load the rest of the mod.

- **Game modes in the game's own menu:** Play > Solo Play > Game Modes lists every installed mode as a tile, with its
  name, the first part of its description and optional square tile art. The game's own deck picker follows. A mode whose
  AI difficulty is "chosen" asks for the difficulty first. On older versions, modes stay in F10 > Practice mode.
- **Menus (new page):** put a tile for your mod into Play > Solo Play and build your own screens of tiles. A tile opens
  another screen, the Game Modes list or a game mode, or shows a locked text such as "Unlocks next week". Back works as
  everywhere in the game, also from one screen to the one before. Forge refuses a tile or entry that wouldn't work in the
  game. Also `tesl menu`, the local API and the MCP tools.
- **Titles (new page):** titles players wear after their name, listed in the profile's Titles tab with the game's
  rarity badges. A title can be owned from the start or earned from your mod's rewards (`title:<name>`), and can be hidden
  until earned. Also `tesl title`.
- **Set icons:** your cards' set shows an icon in the collection's set filter, like the original sets. Choose an image or
  draw a badge from your mod's initials on the mod's Overview page; without one, the game shows a default badge. Also
  `tesl set-icon`.
- **Card voice volume:** new voice lines are matched to the loudness of the game's own card voices, so they no longer
  play much quieter than the originals. A volume setting (−12 to +12 dB) makes them louder or quieter, and "Level
  existing lines" fixes lines you added before. Also `tesl sounds level-card-voices`.
- **Card building fixes:**
  - An action's "when played" effect given to a creature now works, as a Summon effect.
  - New keyword: Ignores Guards (as on Blood Dragon). Picking a card that has only keywords now tells you which ones,
    instead of just "no abilities".
  - Stat changes are labelled Power change, Health change and Times applied. The card text follows them, including
    negative numbers (+2/+0, -1/+0).
  - Abilities that copy, summon or shuffle a card can pick your mod's own cards, and the card text names the card you
    picked.
  - Generated card text matches the original cards: keywords the game already shows on the card (Guard, Charge, Lethal
    and the like) are no longer repeated in the text.
- **Finding the game:** Steam libraries are searched before extra game folders, and a TESL: Everlasting development
  copy is found through its own pointer file.

## 1.0.3 — delete anything you make

- **Delete what you create:** new cards and decks have a Delete button (a card warns you first if a deck, pack,
  opponent, mode or story still uses it). An avatar's own emote line has a Clear button, and a translation language has
  Delete language. Everything else you can make (avatars, card backs, boards, music, packs, AI opponents, game modes,
  stories, extra emotes, sound and card-voice replacements, remastered art, changed original cards) already had one.
- **Undo brings it back:** every delete moves the files to the suite's trash, so Undo (Ctrl+Z, or Overview > History)
  restores them. Removing a card-voice line, an extra emote or a replaced sound now does this too; before, their audio
  files were deleted for good.
- **Uninstall a mod from its Overview page,** or with the Uninstall button on Load order, whether it is turned on or
  not. Uninstalled mods are listed on Load order under "Uninstalled mods", with Restore to bring one back.
- Also on the command line (`tesl card remove`, `tesl deck remove`, `tesl avatar clear-emote`, `tesl translate remove`,
  `tesl mod uninstalled`, `tesl mod restore`), the local API and the MCP tools (`remove_item` for every kind,
  `card_usage`, `uninstall_mod`, `list_uninstalled_mods`, `restore_mod`).

## 1.0.2 — change original cards, choose how cards are available

- **Change an original card in place:** on the Cards page, "Change this card…" copies any original card into your mod.
  Edit its cost, power, health, name, text and rarity there (abilities from the command line, `tesl mod edit`), or
  Restore the original. Every deck that holds the card plays the changed version, in offline play only. Also
  `tesl card change` and `tesl card restore`. Needs TESL: Everlasting 1.0.5 or newer.
- **How players get your cards:** in the mod's settings, choose a full playset right away, or earned like official cards
  (packs, rewards, crafting, the store).
- **Arena drafts:** mod cards join Solo and Versus Arena drafts like official cards. Turn that off for the whole mod in
  its settings, or for one card in its Edit dialog.

## 1.0.1 — fixes

- **Decks with comma names:** card names that contain a comma ("Miraak, Dragonborn", "Let Me Guess, Someone Stole Your
  Sweetroll") now work in deck lists from the command line, the local API and the MCP tools. Separate cards with `;` or
  new lines, or hand over a real list (a JSON array of "Name x3" texts or `{name, count}` objects). Old comma-separated
  lists still work for names without commas, and a list with a mistyped card now says which card was not found.
- **Many sounds at once:** the Sounds page has a "Replace many sounds at once" drop zone. Drop several audio files; each
  is matched to a game sound by its file name (or to one of your cards' voice lines, "<card> Play.wav"), and every file
  gets its own result line. The single-sound drop box also takes several files now (they become takes picked at random).
  Also `tesl bulk sounds` and the `bulk_import` MCP tool (kind `sounds`).
- **Settings for this computer:** nothing machine-specific is built into the program any more. A new Settings page (and
  `tesl settings`) keeps extra game folders, extra Steam folders and the Blender and ffmpeg paths in
  `workspace/settings.json`; leave a path empty and TESL Forge finds the program itself (PATH, Program Files, Steam).
- **Faster:** validating a big mod went from about 16 seconds to under a second; mod fingerprints, mod card files, the
  asset index and asset-path lookups are remembered until the files change (by size and modification time).
- **Faces stay visible in small views:** new cards get deck-list, history and hover framing centred on the face height
  of generated art, with the deck-list art shifted right so faces clear the card name (measured with the game's own
  deck-list row).

## 1.0.0 — first public release

TESL Forge: make mods for TESL: Everlasting without writing code.

- **Windows installer and its own window:** `TESL-Forge-Setup-1.0.0.exe` installs for your user only (no administrator
  prompt, no Python needed). Your mods live in `Documents\TESL Forge` and survive updates and uninstalling. The zip
  version (with the `tesl` command line) is still available.
- **Add or replace almost anything:** cards (any number of abilities taken from any game card, with their numbers
  changed, plus keywords and your own cost, power and health), decks, avatars, emotes, card backs, boards (new table
  art and 3D edits), music, sounds and voices, game modes, stories, AI opponents, card packs, translations and remastered
  game art.
- **Game previews:** cards, card backs, deck banners and boards drawn by the game itself.
- **Stories can reuse the game's own story art:** tiles, banners, act and chapter pictures, maps, discs and portraits.
- **Safe by design:** never changes game files; undo and history, drafts, problems linked to items, load order and
  compatibility checks, search across mods, and packages ready to share.
- **Game audio:** listening to the game's own sounds uses FMOD, which TESL Forge can't ship; the app downloads it once on
  request (Sounds page, "Get game-audio support").
