# Cards

New cards work like original cards: the game draws the frame, cost gem, name banner, type line, attribute icon and rules
text itself from the card data. Only the art is yours.

## In the app (Cards page)
1. **Name** and **template card**. The template sets type (creature, action, item, support), frame, sounds and default
   rules. Search by name or text; filter by attribute and cost.
2. **Cost / Power / Health**, **rarity**, **unique** (one copy per deck).
3. **Rules**, three ways:
   - keep the template's rules;
   - **rules from** another card: its abilities and text on your card's body;
   - **build rules**: keywords (Guard, Charge, Breakthrough, Drain, Lethal, Regenerate, Ward, Rally=2, ...) plus abilities
     copied from any cards, with their numbers and card references changed. A card reference can be **This card**, the
     card you're making, as Brassilisk summons a Brassilisk. An extra attack, as on Tenmar Swiftclaw, is offered as
     "Attacks each turn".
     Cards made before Forge 1.0.7 by borrowing Swiftclaw's rules still attack once; to give one the second attack,
     open it with Edit and add Swiftclaw's abilities again in the card builder, with "Attacks each turn".
   - **no rules** for a vanilla card.
4. **Text**: leave it empty to use the text that matches the rules; type your own when you reword it. If a changed number
   can't be rewritten in the text safely, the result tells you to set the text yourself.
5. **Art**: drop a picture. It's cropped to a square and saved at 1024×1024; previews show the hand (upper part) and board
   (centred portrait) crops.
6. **Voice lines**: on *Sounds & voices*, give the card its own Play, Attack, Death, Hit, Success and Failure lines (unset
   lines keep the template card's voice).

## Command line
```
tesl card new --mod my-mod --name "Jarl's Housecarl" --template "Renowned Legate" --cost 5 --attack 4 --health 4 --art housecarl.png
tesl card new --mod my-mod --name "Greybeard Thu'um" --template "Fireball" --rules-from "Crushing Blow" --cost 2 --art thuum.png
tesl card abilities "Fiery Imp"
tesl card new --mod my-mod --name "Imp Swarm" --template "Fiery Imp" --keywords "Charge" --abilities '[{"card": "Fiery Imp", "ability": "triggered:0", "params": {"<path>": 3}}]'
```

## Set icon
A mod's new cards form their own set in the game's collection. Its emblem shows in Collection > set filter, beside the
original sets' icons. On the mod's page, under **Set icon**, choose an image (it is cropped square and scaled to 128 × 128;
flat light emblems on a transparent background match the originals) or press **Initials badge** for a ring with the mod's
initials. Without one, the game shows TESL: Everlasting's default mod-set badge. Command line:
`tesl set-icon save --mod <mod> --image icon.png` or `tesl set-icon default --mod <mod>`.

## Card art on the board
A creature on the board shows more of its picture than the card in your hand. On TESL: Everlasting older than 1.0.10,
cards made with Forge show the top row of that picture stretched there; 1.0.10 and later fit the board view by itself,
so nothing needs doing. On an older version, `tesl card reframe --mod <mod>` counts the cards with Forge's standard
frame, and `--apply` moves their art so the board shows no stretched row. In the hand, their art then sits a little
lower and looks about 8% larger. `tesl card restore-frames --mod <mod>` (or Undo) puts the old frames back.

## Tips
- Pick a template whose ability is close to what you want, then adjust numbers.
- A mechanic that no original card has can't be built yet; it needs engine work.
- Mod cards are owned as a full playset when the mod is on, and go away when it's off.
- Cards are gameplay content: offline against the AI only.
