# Cards

New cards work like original cards: the game draws the frame, cost gem, name banner, type line, attribute icon and rules
text itself from the card data. Only the art is yours.

## In the app (Cards page)
1. **Name** and **template card**. The template sets type (creature, action, item, support), frame, sounds and default
   rules. Search by name or text; filter by attribute and cost.
2. **Cost / Power / Health**, **rarity**, **unique** (one copy per deck).
   **Attributes**: the template's until you change them; tick one, two or three of the five, or none for a neutral
   card. Deck building counts them (three attributes: a 75-100 card deck). **Creature types** (creatures only): up to
   two of the game's types; Animal, Undead and the Monster Hunter's targets come with a type as on the original cards.
   Command line: `--attributes Strength,Willpower` and `--types "Dark Elf,Vampire"` (`neutral` / `none` to clear).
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
   A count an ability waits for (Namira's Shrine's "four cards") is one of its numbers too; the text follows it.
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

## Premium look
A player who owns a premium copy of a mod card sees it move, like the original premium cards. In the Cards page, press
**Premium** on a card (or **Edit**) and use the **Premium look** section:
- **Preset:** the original card whose premium look your card borrows: its moving textures (a wavy warp, drifting
  clouds, smoke or snow, sparkles and light, a colour glow) and their speeds. The list has only names that load in the
  game, grouped by what moves: fire and embers, snow and frost, leaves, water, lightning and magic, light and shine,
  clouds, smoke and mist. Without a choice the card uses Cartel Arcanist.
- **Mask:** a picture you paint over your card's art that says where each effect goes, one channel each:
  - **red:** the art itself ripples (heat haze, water, cloth, leaves). On a face or a body it only wobbles; nothing
    makes a figure act or move like animation;
  - **green:** the colours cycle and a light pans across (strong on some presets: use a little);
  - **blue:** the preset's drifting overlay (clouds, smoke, snow) covers the art;
  - **alpha** (opacity): added light and sparkles glow on top.

  White is the full effect, black none, grey partly. Save it as a PNG with all four channels, the same square as the
  art. Only the part of the art the card shows matters: the guide draws it over your art (white frame: a card in hand;
  dashed gold frame: a creature on the board), and **Download a starting mask** gives a black square with those frames
  and your art faintly drawn, to paint on in any paint program. Without a mask of its own the card gets a soft default:
  a still centre and gentle movement toward the edges, on any art.
- **Strength:** speed, ripple, colour glow, and light and sparkles, each as a multiple of the preset's own value
  (x1 = as the original card has it).
- **Moving pictures (make your own):** the preset brings four pictures that move over your art. Keep the preset's,
  or import your own for any of them:
  - **Drifting overlay** (where the mask is blue): clouds, smoke, mist, snow, falling leaves, drifting in a straight
    line. Its transparency says where it covers the art, so it needs real transparency.
  - **Light and sparkles** (mask alpha): bright shapes on black, added as light. It scrolls or spins around a point,
    depending on the preset. It can only brighten.
  - **Colour pan** (mask green): a soft light pattern that sweeps along a swirl and shifts the art's colours.
  - **Ripple map** (mask red): not a picture anyone sees, but a data picture that tells the art which way to bend (red
    = left or right, green = up or down, mid grey = no push). Use smooth red and green noise; a painting or photo gives
    a messy warp.

  Every picture moves past its own edges, so it must tile, and it must be square with a side that is a power of two
  (16 to 2048; 512 like the originals). Forge refuses a picture that isn't, and says why. **Download the preset's
  picture** gives the original as a starting point (already tileable, the right size), **2×2 tile check** shows four
  copies side by side so seams show, and **Tiling** sets how often the picture repeats across and down the art
  (empty = the preset's). What these pictures can't do: no frame-by-frame animation (each is one still image that
  scrolls, swirls or spins as a whole), one direction and speed per picture for the whole card, one picture per slot,
  light only brightens and the overlay only covers, the ripple only bends what is painted, and the frame's glow is
  shared by every premium card.
- **Premium copies move:** turn it off and premium copies show the normal face.

The preview in that section is approximate (stand-in textures in the app, your own pictures drawn scrolling); the real
look is in the game. Command line:
`tesl card premium --mod <mod> --card <card> [--preset <name>] [--mask mask.png] [--strength speed=0.5] [--off]
[--guide guide.png] [--template start.png] [--texture overlay=mist.png] [--no-texture overlay] [--tiling overlay=2,1]
[--preset-picture overlay start.png] [--tile-check overlay tile.png]`, and `tesl card premium-presets [--q fire]` lists the presets. Agent tools:
`premium_presets`, `card_premium`. The game shows premium looks with a TESL: Everlasting version that has them; older
versions show the normal face.

## Tips
- Pick a template whose ability is close to what you want, then adjust numbers.
- A mechanic that no original card has can't be built yet; it needs engine work.
- Mod cards are owned as a full playset when the mod is on, and go away when it's off.
- Cards are gameplay content: offline against the AI only.
