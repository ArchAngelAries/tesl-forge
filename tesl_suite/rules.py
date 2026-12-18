"""No-code rule editor: card rules built from building blocks the game already runs.

A card's rules are original rule graphs (triggered effects such as Summon or Last Gasp, the play effect of an action or
item, auras, activated abilities) plus keyword attributes. The editor composes a new card from
  - keywords (on/off attributes: Guard, Charge, Lethal, Ward, Drain, ...; Rally N), and
  - any number of abilities taken from existing cards, each with its parameters editable: amounts (damage, healing, tokens,
    stat changes, thresholds) and card references (the card it summons, transforms into, ...).
Abilities are copied whole from cards the offline engine runs natively, so the result plays without new code; only the
parameters change. A truly new mechanic (one no card has) needs engine work and is reported as such.
"""
from __future__ import annotations

import copy
import re

KEYWORDS = [  # (label, attribute, kind)
    ("Guard", "Taunt", "bool"), ("Charge", "Charge", "bool"), ("Lethal", "Deathtouch", "bool"), ("Ward", "Ward", "bool"),
    ("Breakthrough", "Breakthrough", "bool"), ("Drain", "Drain", "bool"), ("Regenerate", "Regenerate", "bool"), ("Cover", "Cover", "bool"),
    ("Prophecy", "Prophecy", "bool"), ("Rally", "Rally", "int"), ("Immune to Silence", "ImmuneToSilence", "bool"),
    ("Can't attack", "CannotAttack", "bool"), ("Attacks either lane", "CanAttackOtherLane", "bool"),
    ("Ignores Guards", "IgnoreTaunt", "bool"),
]
# As the original cards (checked 2026-11-29 over every production creature): the game draws these keywords from the
# card's attributes, so their texts never name them (0 of 38 Charge creatures, none of 158 Guard creatures as a line);
# the generated text leaves them out too.
DRAWN_KEYWORDS = {"Taunt", "Charge", "Deathtouch", "Ward", "Breakthrough", "Drain", "Regenerate", "Prophecy", "Rally", "Cover"}
# Rule keywords the originals write in their text, in the originals' words (Adoring Fan, Blood Dragon).
KEYWORD_SENTENCE = {"ImmuneToSilence": "Immune to Silence.", "CannotAttack": "Can't attack.",
                    "CanAttackOtherLane": "May attack creatures in any lane.", "IgnoreTaunt": "Ignores Guards."}
BOTH_LANES_AND_GUARDS = "Ignores Guards and may attack creatures in any lane."
KEYWORD_TEXT = {"Taunt": "Guard", "Deathtouch": "Lethal"}
ABILITY_FIELDS = {"triggered": "TriggeredEffects", "play": "ActionPlayInformation", "aura": "Auras"}
# Rule parts the game keeps as a card attribute instead of a rule graph (Tenmar Swiftclaw's "May attack an extra time each
# turn" is NumAttacksPerTurn 2): listed and borrowed like abilities ("attr:<attribute>", its value the one parameter), copied
# with a card's rules and reset when the rules are replaced. {attribute: (the game's default, label, parameter label)}
SELF = "self"   # a card parameter's value meaning the card being made or edited ("This card" in the app)
RULE_ATTRS = {"NumAttacksPerTurn": (1, "Attacks each turn", "Attacks each turn")}
# FRG-34: more rule flags the game keeps as card attributes, not graphs (Serpentine Stalker's "May move to attack creatures
# in the other lane" is MoveToAttackOtherLane; Lydia's "guards both lanes" is GuardsBothLanes). Checked 2026-12-08 over
# every original card. "Rules from" carries each one the source card has (and drops the card's own when the source has
# none). A single borrowed ability carries one only when RULE_FLAG_PAIRS ties it to that ability's shape; the others are
# rules of the whole card (Lydia has no ability to borrow), so they come only with "rules from". {attribute: default}
# Left out: supports' uses (AbilityUsesPerTurn, TotalUsesAllowed, UnlimitedUses), board and avatar entities
# (Indestructible, CannotCounterattack, StartingHealth, PercentDamageTaken), OblivionGateLevel and BoardSplash.
RULE_FLAGS = {name: False for name in (
    "MoveToAttackOtherLane", "GuardsBothLanes", "CanAttackFriendlies", "CanAttackFriendFace", "CanOnlyAttackCreatures",
    "CanBeAttackedFromAnyLane", "Colossal", "DrainOnBothTurns", "SlayOnBothTurns", "ImmuneToLethal", "ImmuneToEnemyActionTargeting",
    "ImmuneToEnemyKeywords", "ImmuneToCover", "ImmuneToFreeze", "ImmuneToActionDamage", "ImmuneToWounded", "ImmuneMusic",
    "ImmuneToEnemyCliffCreatures", "ImmuneToEnemyDragons", "Betray", "HasEmpower", "Mobilize")}
RULE_FLAGS["ExaltCost"] = 0


def _moves_lane_to_attack(ability: dict) -> bool:
    return ability.get("TriggerType") == "WhenCardPreparesAttack" and "CardActions+ChangeLane" in repr(ability)


def _exalts(ability: dict) -> bool:
    return ability.get("TriggerType") in ("PrepareExalt", "PrepareExaltWithRing", "Exalt")


# (attribute, the borrowed ability it belongs to, an original card that has both, test). Not paired, because the ability
# alone can't tell (the same shape exists on cards without the flag): Betray and HasEmpower (an action's play effect),
# Mobilize (an item), SlayOnBothTurns and CanAttackFriendlies (a Slay ability), the rest (no ability at all).
RULE_FLAG_PAIRS = [
    ("MoveToAttackOtherLane", "When it attacks: it changes lane (ChangeLane)", "Serpentine Stalker", _moves_lane_to_attack),
    ("ExaltCost", "an Exalt trigger (PrepareExalt, PrepareExaltWithRing, Exalt)", "Clockwork City Pilgrim", _exalts),
]
TRIGGER_LABEL = {"Summon": "Summon", "LastGasp": "Last Gasp", "Deathrattle": "Last Gasp", "WhenCardPreparesAttack": "When it attacks",
                 "Slay": "Slay", "Pilfer": "Pilfer", "WhenCardEntersBoard": "When a creature is summoned", "WhenPlayerTurnStarts": "Start of your turn", "WhenPlayerTurnEnds": "End of your turn"}
VALUE_LABEL = {"HealthLoss": "Damage", "HealthGain": "Healing", "NumTokens": "How many", "NumCards": "How many cards", "Value": "Amount",
               "StackCount": "Times applied"}
STAT_LABEL = {"Attack": "Power change", "MaxHealth": "Health change", "ManaCost": "Cost change", "Health": "Health change"}
# FRG-40: a requirement's count ("if you played four cards this turn": Namira's Shrine) is a plain number beside a comparison
COMPARE_WORDS = {"GreaterThanOrEqualTo": "at least", "GreaterThan": "more than", "LessThanOrEqualTo": "at most",
                 "LessThan": "fewer than", "EqualTo": "exactly"}
NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def _walk(o, path, out, attr_name=None):
    if isinstance(o, dict):
        if o.get("ValueMethod") == "Constant" and isinstance(o.get("ConstantValue"), (int, float)) and o.get("ConstantValue"):
            if not any("Weight" in str(p) for p in path):
                label = VALUE_LABEL.get(str(path[-1]), str(path[-1])) if path else "Amount"
                out.append({"path": path + ["ConstantValue"], "value": o["ConstantValue"], "label": label, "type": "number"})
        cmp = next((o[k] for k in ("Count_Is", "Is", "Check") if o.get(k) in COMPARE_WORDS), None)
        if (cmp and isinstance(o.get("Value"), int) and not isinstance(o["Value"], bool) and o["Value"]
                and any("Requirement" in str(p) for p in path) and not any("Weight" in str(p) for p in path)):
            out.append({"path": path + ["Value"], "value": o["Value"], "label": f"Count needed ({COMPARE_WORDS[cmp]})", "type": "number"})
        if "AttributeModifications" in o and isinstance(o["AttributeModifications"], list):
            for i, m in enumerate(o["AttributeModifications"]):
                if isinstance(m, dict) and isinstance(m.get("Value"), (int, float)) and not isinstance(m.get("Value"), bool):
                    out.append({"path": path + ["AttributeModifications", i, "Value"], "value": m["Value"],
                                "label": STAT_LABEL.get(m.get("AttributeName") or m.get("Attribute"), str(m.get("AttributeName") or m.get("Attribute") or "Change") + " change"),
                                "type": "number"})
        if isinstance(o.get("CardIdReference"), int) and o["CardIdReference"] not in (0, -1):
            out.append({"path": path + ["CardIdReference"], "value": o["CardIdReference"], "label": "Card", "type": "card"})
        for k, v in o.items():
            if k in ("AttributeModifications",):
                continue
            _walk(v, path + [k], out)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            _walk(v, path + [i], out)


def abilities_of(card: dict) -> list[dict]:
    """The card's abilities, each with an id ('triggered:0', 'play:0', 'aura:0', 'activated:0') and its parameters."""
    out = []
    for kind, field in ABILITY_FIELDS.items():
        for i, a in enumerate(card.get(field) or []):
            params = []
            _walk(a, [], params)
            trig = a.get("TriggerType") if kind == "triggered" else None
            out.append({"id": f"{kind}:{i}", "kind": kind, "trigger": trig,
                        "label": TRIGGER_LABEL.get(trig, trig) if trig else {"play": "When played", "aura": "Ongoing (aura)"}[kind],
                        "targeting": a.get("ClientTargetingType") or a.get("PlayTargetingType"), "params": params})
    act = card.get("ActivatedAbility") or {}
    for i, g in enumerate(act.get("AbilityGroups") or []):
        params = []
        _walk(g, [], params)
        out.append({"id": f"activated:{i}", "kind": "activated", "trigger": None, "label": "Activate", "targeting": act.get("TargetingType"), "params": params})
    attrs = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    for name, (default, label, _) in RULE_ATTRS.items():
        if isinstance(attrs.get(name), int) and attrs[name] > default:      # an extra attack, never "can't attack" (Double cards' 0)
            out.append({"id": f"attr:{name}", "kind": "attr", "trigger": None, "label": label, "targeting": None,
                        "params": _attr_params(name, attrs[name])})
    return out


def _attr_params(name: str, value) -> list[dict]:
    return [{"path": ["Value"], "value": value, "label": RULE_ATTRS[name][2], "type": "number"}]


def copy_rule_attrs(card: dict, source: dict, flags: bool = True) -> list[str]:
    """Give `card` the rule attributes of `source` (the game's default where `source` has none). An attribute is added only
    when `source` has more than the default: actions, items and supports don't carry NumAttacksPerTurn.
    flags: also carry in `source`'s rule flags (RULE_FLAGS). A flag is only ever added here, never taken away: a flag the
    card has is its creator's choice (see drop_source_flags). Returns a note per flag added."""
    have = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    attrs = {a.get("Name"): a.get("Value") for a in source.get("EntityAttributes") or []}
    for name, (default, _, _) in RULE_ATTRS.items():
        value = attrs.get(name, default)
        if isinstance(value, int) and value > default:
            _set_attr(card, name, value)
        elif isinstance(have.get(name), int) and have[name] > default:   # its own extra goes; a Double card's 0 stays
            _set_attr(card, name, default)
    if not flags:
        return []
    return carry_flags(card, {n: v for n, v in attrs.items() if n in RULE_FLAGS},
                       f"it comes with {source.get('Name') or 'the source card'}'s rules")


def _flag_words(name: str, value) -> str:
    return f"{name} {value}" if not isinstance(value, bool) else name


def carry_flags(card: dict, values: dict, why: str) -> list[str]:
    """Set the rule flags in `values` that differ from the game's default; one plain note for those that changed."""
    have = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    added = []
    for name, value in values.items():
        if name in RULE_FLAGS and value not in (None, RULE_FLAGS[name]) and have.get(name) != value:
            _set_attr(card, name, value)
            added.append(_flag_words(name, value))
    return [f"Rule added: {', '.join(added)} ({why})"] if added else []


def drop_source_flags(card: dict, old: dict | None, new: dict | None) -> list[str]:
    """The creator changed this card's "rules from" source in this edit: the flags that came with the OLD source (it has
    them, the card has the same value, and the new source doesn't bring them) go back to the default. A flag the old
    source didn't have is the card's own and stays; with the old source unknown (None) nothing is taken away."""
    if not old:
        return []
    have = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    was = {a.get("Name"): a.get("Value") for a in old.get("EntityAttributes") or []}
    now = {a.get("Name"): a.get("Value") for a in (new or {}).get("EntityAttributes") or []}
    gone = []
    for name, default in RULE_FLAGS.items():
        if was.get(name) not in (None, default) and have.get(name) == was[name] and now.get(name) in (None, default):
            _set_attr(card, name, default)
            gone.append(name)
    return ([f"Rule removed: {', '.join(gone)} (it came with {old.get('Name') or 'the old source'}'s rules, "
             f"which this card no longer takes)"] if gone else [])


def paired_flags(donor: dict, ability: dict) -> dict:
    """The rule flags a borrowed triggered ability needs, with the donor's values (RULE_FLAG_PAIRS)."""
    attrs = {a.get("Name"): a.get("Value") for a in donor.get("EntityAttributes") or []}
    return {name: attrs[name] for name, _, _, needs in RULE_FLAG_PAIRS
            if needs(ability) and attrs.get(name) not in (None, RULE_FLAGS[name])}


def keywords_of(card: dict) -> dict:
    attrs = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    return {label: attrs.get(attr) for label, attr, _ in KEYWORDS if attr in attrs}


def _set(o, path, value):
    for p in path[:-1]:
        o = o[p]
    o[path[-1]] = value


def _ability(donor: dict, ability_id: str) -> tuple[str, object]:
    kind, _, index = ability_id.partition(":")
    if kind == "attr":
        attrs = {a.get("Name"): a.get("Value") for a in donor.get("EntityAttributes") or []}
        if index not in RULE_ATTRS or index not in attrs:
            raise ValueError(f"{donor.get('Name')} has no ability {ability_id}")
        return kind, {"Name": index, "Value": attrs[index]}
    i = int(index or 0)
    if kind in ABILITY_FIELDS:
        items = donor.get(ABILITY_FIELDS[kind]) or []
        if i >= len(items):
            raise ValueError(f"{donor.get('Name')} has no ability {ability_id}")
        return kind, copy.deepcopy(items[i])
    if kind == "activated":
        groups = (donor.get("ActivatedAbility") or {}).get("AbilityGroups") or []
        if i >= len(groups):
            raise ValueError(f"{donor.get('Name')} has no ability {ability_id}")
        return kind, copy.deepcopy(groups[i])
    raise ValueError(f"Unknown ability kind '{kind}' (triggered, play, aura, activated, attr)")


# FRG-33: an item's abilities act through the card it is equipped to ("the wielder": a selector IsEquippedWith Item Self,
# and ItemUsesWielderAsEffectSource). On a creature or support that borrows one, "the wielder" is the card itself (the
# selector becomes CardRoleType Self, as tested in the game with Staff of Sparks' aura). Triggers that only an item has
# (equipped, its Last Gasp, transformed into...) and abilities naming the wielder in other ways can't be carried over safely,
# so they are refused with a note instead of making a card that does nothing.
ITEM_TRIGGERS_FOR_OTHERS = {"Summon", "WhenPlayerTurnEnds", "WhenPlayerTurnStartsCleanup"}
ITEM_ONLY_MARKS = {"IsEquippedToRole": "it names the card the item is equipped to", "SharesCreatureTypeWithWielder": "it compares with the wielder's type",
                   "'UseItemOwner': True": "it acts from the wielder's place"}
ITEM_STAT_LINE = re.compile(r"\[if:[^,\]]*,\s*\+\[var:\d+,-?\d+\]/\+\[var:\d+,-?\d+\]\s*(?:<br>)?\s*\]|\[?\+\[var:\d+,-?\d+\]/\+\[var:\d+,-?\d+\]\]?")


def _wielder_to_self(o) -> bool:
    """Replace every "equipped with this item" selector by "this card"; False when another item is named."""
    ok = True
    if isinstance(o, dict):
        if str(o.get("$type", "")).endswith("CardConditionals+IsEquippedWith"):
            if o.get("Item") != "Self":
                return False
            check = o.get("Check", "Is")
            o.clear()
            o.update({"Check": check, "Role": "Self", "$type": "SPTESL.CardConditionals+CardRoleType"})
            return True
        for v in o.values():
            ok = _wielder_to_self(v) and ok
    elif isinstance(o, list):
        for v in o:
            ok = _wielder_to_self(v) and ok
    return ok


def item_ability_for_card(kind: str, ability: dict) -> tuple[dict | None, str | None]:
    """An item's ability for a creature or support that borrows it: (the translated ability, None), or (None, why not)."""
    trig = ability.get("TriggerType") if kind == "triggered" else None
    if kind not in ("aura", "triggered"):
        return None, "an item's play effect chooses what to equip"
    if kind == "triggered" and trig not in ITEM_TRIGGERS_FOR_OTHERS:
        return None, f"Forge can't carry an item's '{TRIGGER_LABEL.get(trig, trig)}' trigger to another kind of card"
    text = repr(ability)
    for mark, why in ITEM_ONLY_MARKS.items():
        if mark in text:
            return None, why
    out = copy.deepcopy(ability)
    if not _wielder_to_self(out):
        return None, "it names another item"
    if "ItemUsesWielderAsEffectSource" in out:
        out["ItemUsesWielderAsEffectSource"] = False   # the card itself is the source
    return out, None


def item_text_for_card(text: str, name: str | None) -> str:
    """An item's ability text for the card that borrows it: no item stat line, no raw [var:...], "the wielder" named."""
    t = ITEM_STAT_LINE.sub("", text or "")
    t = re.sub(r"\[var:\d+,(-?\d+)\]", r"\1", t)
    t = re.sub(r"^(?:\s|<br>)+", "", t)
    who = name or "this card"
    t = re.sub(r"\b[Tt]he wielder's\b", who + "'s", t)
    t = re.sub(r"\bThe wielder\b", who, t)
    return re.sub(r"\bthe wielder\b", who, t)


def adapt_item_rules(card: dict, donor: dict) -> list[str]:
    """After "rules from" an item onto a creature or support: translate its abilities as item_ability_for_card does, or
    refuse (ValueError) when one can't be carried over. Returns notes."""
    if donor.get("Definition") != "Item" or card.get("Definition") in (None, "Item"):
        return []
    if donor.get("ActionPlayInformation"):
        raise ValueError(f"{donor.get('Name')}: an item's play effect chooses what to equip, so its rules can't go on a "
                         f"{str(card.get('Definition')).lower()}; take its abilities one by one instead")
    for field, kind in (("TriggeredEffects", "triggered"), ("Auras", "aura")):
        new = []
        for a in card.get(field) or []:
            b, why = item_ability_for_card(kind, a)
            if b is None:
                raise ValueError(f"{donor.get('Name')}: this item's rules can't go on a {str(card.get('Definition')).lower()}: {why}")
            new.append(b)
        card[field] = new
    return [_item_stats_note(donor)] if _item_stats_note(donor) else []


def _item_stats_note(donor: dict) -> str | None:
    attrs = {a.get("Name"): a.get("Value") for a in donor.get("EntityAttributes") or []}
    atk, hp = attrs.get("Attack") or 0, attrs.get("MaxHealth") or 0
    if atk or hp:
        return (f"{donor.get('Name')}: its +{atk}/+{hp} is the item's own stats, not part of the ability; "
                f"set this card's power and health instead")
    return None


def play_as_summon(play: dict) -> dict:
    """An action's play ability (ActionPlayInformation) as a creature's or item's Summon trigger: the same effects and
    targets; a required target becomes optional, as on the original Summon creatures (it can be played with none)."""
    targeting = play.get("PlayTargetingType") or "NoTarget"
    empty_key = {"RawKey": None}
    return {
        "EffectGroup": copy.deepcopy(play.get("EffectGroup") or {"Effects": []}), "TriggerType": "Summon", "SortOrder": "EndOfActiveQueue",
        "AfterRuneBreaks": False, "AreaEffect": False, "AllowReentrancy": False, "IgnoredByClientLog": False, "UseGenericIcon": False,
        "CanMergeEffectsWithSelf": False, "ComplexMergeEffectsWithSelf": False, "SanitizeRule": "Default",
        "ClientTargetingType": "OptionalTarget" if targeting == "RequiredTarget" else targeting,
        "TargetSelectors": copy.deepcopy(play.get("TargetSelectors") or []), "OpponentChooses": False, "SecretTarget": False,
        "ItemUsesWielderAsEffectSource": False, "AiTargetRules": copy.deepcopy(play.get("AiTargetRules") or {}),
        "EffectTargetWeight": copy.deepcopy(play.get("ActionTargetWeight") or {}), "TargetingPrompt": dict(empty_key),
        "CustomUiType": play.get("CustomUiType") or "None", "OptionalCustomUiType": bool(play.get("OptionalCustomUiType")),
        "CustomUiPrompt": dict(empty_key), "CustomUiEffectGroups": copy.deepcopy(play.get("CustomUiEffectGroups") or []),
        "PostCustomUiEffectGroup": copy.deepcopy(play.get("PostCustomUiEffectGroup") or {"Effects": []}),
        "TriggerValueRequirements": [], "TriggerCardRequirements": [], "TriggerPlayerRequirements": [],
        "BeforeTargetingCardRequirements": [], "BeforeTargetingPlayerRequirements": [],
    }


def _set_attr(card: dict, name: str, value) -> None:
    for a in card.setdefault("EntityAttributes", []):
        if a.get("Name") == name:
            a["Value"] = value
            return
    card["EntityAttributes"].append({"Value": value, "Name": name, "$type": "SPTESL.BoolAttribute" if isinstance(value, bool) else "SPTESL.IntAttribute"})


STAT_PAIR = re.compile(r"([+-])(\d+)/([+-])(\d+)")


def _signed(v: int) -> str:
    return ("-" if v < 0 else "+") + str(abs(v))


def _retext(text: str, changes: list[tuple], notes: list, label: str) -> str:
    """Rewrite a changed number in the text only when it appears there exactly once; otherwise leave the text and say so.
    A power or health change rewrites its side of the one "+P/+H" in the text, sign included."""
    for old, new, what in changes:
        if old == new:
            continue
        if what in ("Power change", "Health change"):
            pairs = STAT_PAIR.findall(text)
            if len(pairs) == 1:
                side = 0 if what == "Power change" else 1
                text = STAT_PAIR.sub(lambda m: (_signed(new) + "/" + m.group(3) + m.group(4)) if side == 0 else (m.group(1) + m.group(2) + "/" + _signed(new)), text)
                continue
        pat = re.compile(r"(?<![\d\w/])(?<!/[+-])" + re.escape(str(abs(old))) + r"(?![\d\w/])")   # never a side of "+P/+H"
        word = re.compile(r"\b" + NUMBER_WORDS[abs(old)] + r"\b", re.I) if abs(old) < len(NUMBER_WORDS) and abs(new) < len(NUMBER_WORDS) else None
        if len(pat.findall(text)) == 1:
            text = pat.sub(str(abs(new)), text)
        elif not pat.findall(text) and word and len(word.findall(text)) == 1:   # "four cards" (FRG-40)
            text = word.sub(lambda m: NUMBER_WORDS[abs(new)].capitalize() if m.group(0)[0].isupper() else NUMBER_WORDS[abs(new)], text)
        else:
            notes.append(f"{label}: {what} changed {old} -> {new}; update the card text to match")
    return text


def _keyword_sentences(on: set) -> list[str]:
    both = {"IgnoreTaunt", "CanAttackOtherLane"}
    first = [BOTH_LANES_AND_GUARDS] if both <= on else []      # Blood Dragon's own sentence
    return first + [KEYWORD_SENTENCE[a] for a in KEYWORD_SENTENCE if a in on and not (first and a in both)]


def _keyword_text(text: str, before: list[str], after: list[str], notes: list[str]) -> str:
    """The card's own text with only the changed keyword sentences added or removed (each is a whole line)."""
    parts = re.split(r"(<br\s*/?>|\n)", text) if text else []      # line, separator, line, ...
    plain = lambda line: re.sub(r"<[^>]+>", "", line).replace("\u00a0", " ").strip()
    for sentence in (s for s in before if s not in after):
        i = next((i for i in range(0, len(parts), 2) if plain(parts[i]) == sentence), None)
        if i is None:
            notes.append(f"'{sentence}' is off, but the text has no such line; check the card text")
        else:
            del parts[i:i + 2]
            if i and i == len(parts):
                parts.pop()                                        # it was the last line: its separator goes too
    said = {plain(line) for line in parts[::2]}
    new = [s for s in after if s not in before and s not in said]
    return "<br>".join(new + (["".join(parts)] if parts else []))


def rare_defaults(card: dict, donor: dict, used) -> list[str]:
    """FRG-43: a counter the borrowed rules read or change starts at the donor's value (College of Winterhold's
    CollegeOfWinterHoldCounter starts at 1; without it the count began at 0). Adds the donor's DefaultRareAttributes whose
    key appears in `used` (the borrowed graphs and text assignments) and the card lacks. Returns the keys added."""
    text = repr(used)
    have = {d.get("Key") for d in card.get("DefaultRareAttributes") or []}
    added = []
    for d in donor.get("DefaultRareAttributes") or []:
        k = d.get("Key")
        if k and k != "None" and k not in have and f"'{k}'" in text:
            card.setdefault("DefaultRareAttributes", []).append(copy.deepcopy(d))
            have.add(k)
            added.append(k)
    return added


def activation_uses(card: dict, donor: dict) -> str | None:
    """FRG-44: the game lets a card activate only while it has uses left this turn (AbilityUsesPerTurn above 0), so an
    activated ability on a card without uses could never be used. The card gets the donor's uses. On a creature or an item
    only the uses per turn: the game removes any card whose total uses are spent. Returns a note, None when nothing changed."""
    attrs = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    if (attrs.get("AbilityUsesPerTurn") or 0) > 0 or attrs.get("UnlimitedUses"):
        return None
    d = {a.get("Name"): a.get("Value") for a in donor.get("EntityAttributes") or []}
    per_turn = d.get("AbilityUsesPerTurn") or 1
    _set_attr(card, "AbilityUsesPerTurn", per_turn)
    if card.get("Definition") == "Support":
        for name in ("TotalUsesAllowed", "UnlimitedUses"):
            if name in d:
                _set_attr(card, name, d[name])
        total = "unlimited" if d.get("UnlimitedUses") else (f"{d['TotalUsesAllowed']} in all" if d.get("TotalUsesAllowed") else "no limit in all")
        return f"uses: {per_turn} per turn, {total} (as {donor.get('Name')})"
    return (f"uses: {per_turn} per turn, no limit in all (a {str(card.get('Definition')).lower()} is removed when its total uses "
            f"are spent, so {donor.get('Name')}'s total is left out). A support is the reliable place for an activated ability; "
            f"on a creature the game may start an attack instead when it is clicked")


def compose(card: dict, abilities: list[dict], keywords: dict | None, find) -> dict:
    """Give `card` exactly the listed abilities (copied from donors, parameters changed) and keyword values.
    abilities: [{"card": donor ref, "ability": "triggered:0", "params": {"<path joined by .>": value}}]; find(ref) -> card dict.
    abilities None: the card keeps its rules and its own text; only changed keyword sentences are added or removed.
    Returns {"text": suggested card text (None: unchanged), "notes": [...]}."""
    notes, texts = [], []
    own_id = (card.get("ResourceId") or {}).get("Id")
    attrs = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    before = {a for a in KEYWORD_SENTENCE if attrs.get(a)}
    if abilities is not None:
        for field in ABILITY_FIELDS.values():
            card[field] = []
        card["ActivatedAbility"] = {"TargetingType": "NoTarget", "TargetSelectors": [], "AbilityGroups": []}
        copy_rule_attrs(card, {})      # an extra attack goes with the old rules, unless an ability below brings it
        fx, refs, first_act, first_play, mech, summons, act_donor = [], [], None, None, [], 0, None
        by_donor = {}   # FRG-46: donor id -> index in texts; its abilities share one sentence
        for spec in abilities:
            donor = find(str(spec["card"]))
            kind, item = _ability(donor, spec["ability"])
            plist = (_attr_params(item["Name"], item["Value"]) if kind == "attr" else
                     abilities_of({ABILITY_FIELDS.get(kind, "x"): [item]} if kind != "activated" else {"ActivatedAbility": {"AbilityGroups": [item]}})[0]["params"])
            params = {".".join(map(str, p["path"])): p for p in plist}
            changes, renames = [], []
            for key, value in (spec.get("params") or {}).items():
                if key not in params:
                    raise ValueError(f"{donor.get('Name')} {spec['ability']}: no parameter {key}")
                p = params[key]
                if p["type"] == "card" and str(value).strip().lower() == SELF:
                    new = own_id      # "This card" (FRG-30): the card's own id, also on a new card that is not saved yet
                else:
                    new = int(value)
                _set(item, p["path"], new)
                if p["type"] == "number":
                    changes.append((p["value"], new, p["label"]))
                elif p["type"] == "card" and new != p["value"]:
                    renames.append((p["value"], new))
            from_item = donor.get("Definition") == "Item" and card.get("Definition") not in (None, "Item") and kind != "attr"
            if from_item:   # FRG-33: "the wielder" becomes this card, or the ability is refused
                item, why = item_ability_for_card(kind, item)
                if item is None:
                    raise ValueError(f"{donor.get('Name')} {spec['ability']}: can't go on a {str(card.get('Definition')).lower()} "
                                     f"because {why}; give it to an item instead")
                stats = _item_stats_note(donor)
                if stats and stats not in notes:
                    notes.append(stats)
            if kind == "attr":
                _set_attr(card, item["Name"], item["Value"])
            elif kind == "activated":
                if first_act is None:
                    first_act = donor.get("ActivatedAbility") or {}
                    act_donor = donor
                    card["ActivatedAbility"]["TargetingType"] = first_act.get("TargetingType", "NoTarget")
                    card["ActivatedAbility"]["TargetSelectors"] = copy.deepcopy(first_act.get("TargetSelectors") or [])
                card["ActivatedAbility"]["AbilityGroups"].append(item)
            elif kind == "play" and card.get("Definition") not in (None, "Action"):
                card["TriggeredEffects"].append(play_as_summon(item))
                summons += 1
            else:
                card[ABILITY_FIELDS[kind]].append(item)
                if kind == "play" and first_play is None:
                    first_play = donor
                if kind == "triggered":   # Serpentine Stalker's lane move needs its flag
                    notes += carry_flags(card, paired_flags(donor, item), f"{donor.get('Name') or 'the borrowed card'}'s ability needs it")
            fx += [r for r in donor.get("CardFxRelations") or [] if r not in fx]
            refs += [r for r in donor.get("CardReferences") or [] if r not in refs]
            mech += [m for m in donor.get("MechanicsEntries") or [] if m.get("MechanicType") not in [x.get("MechanicType") for x in mech]]
            # FRG-38: text the game fills from these rules (Hannibal Traven lists his learned actions by a tag)
            dyn = card.setdefault("DynamicTextAssignments", [])
            dyn += [copy.deepcopy(a) for a in donor.get("DynamicTextAssignments") or []
                    if a.get("Tag") not in [x.get("Tag") for x in dyn]]
            rare_defaults(card, donor, [item, donor.get("DynamicTextAssignments"), donor.get("ActivatedAbility") if kind == "activated" else None])
            donor_id = (donor.get("ResourceId") or {}).get("Id", id(donor))
            again = by_donor.get(donor_id)
            if again is not None:   # another ability of the same card: its numbers go into the sentence already there
                t = texts[again]
            else:
                t = re.sub(r"\s+", " ", donor.get("Description") or "").strip()
                if donor.get("Name") and card.get("Name"):
                    t = t.replace(donor["Name"], card["Name"])      # "When Fiery Imp attacks" -> the new card's name
                if from_item:
                    t = item_text_for_card(t, card.get("Name"))      # no item stat line; "the wielder" is this card
            t = _retext(t, changes, notes, donor.get("Name") or "ability")
            for old_id, new_id in renames:   # the named card follows a changed card reference (an original or a mod card)
                try:
                    old_name = find(str(old_id)).get("Name")
                    new_c = card if new_id == own_id else find(str(new_id))
                except (KeyError, ValueError):
                    old_name, new_c = None, None
                if old_name and new_c and t.count(old_name) == 1:
                    t = t.replace(old_name, new_c.get("Name") or old_name)
                    notes.append(f"{donor.get('Name') or 'ability'}: now names {new_c.get('Name')}; check the text's numbers for that card")
                elif new_c and not (new_id == own_id and (card.get("Name") or "\0") in t):   # "This card" with its name already in the text: nothing to update
                    notes.append(f"{donor.get('Name') or 'ability'}: card changed to {new_c.get('Name')}; update the card text to match")
            if kind == "play" and card.get("Definition") not in (None, "Action") and t and not t.startswith("<b>"):
                t = "<b><color=E9E0CD>Summon:</color></b> " + t
            if again is not None:
                texts[again] = t
            elif t and t not in texts:
                by_donor[donor_id] = len(texts)
                texts.append(t)
            elif t:
                by_donor[donor_id] = texts.index(t)
        if act_donor is not None:
            used = activation_uses(card, act_donor)
            if used:
                notes.append(used)
        if summons:
            notes.append(f"{summons} 'When played' abilit{'y' if summons == 1 else 'ies'} of an action now trigger{'s' if summons == 1 else ''} as Summon on this {card.get('Definition', 'card').lower()}")
        card["CardFxRelations"] = fx
        card["MechanicsEntries"] = copy.deepcopy(mech)     # tooltips of the abilities the card now has
        if refs:
            card["CardReferences"] = refs
        if first_play is not None and first_play.get("PlayRequirements"):
            card["PlayRequirements"] = copy.deepcopy(first_play["PlayRequirements"])
        if len(texts) > 1:
            notes.append("text combines the donor cards' texts; check it reads as one card")
    on, after = set(), set(before)
    for label, attr, kind in KEYWORDS:
        if not keywords or label not in keywords:
            continue
        v = keywords[label]
        value = int(v or 0) if kind == "int" else bool(v)
        _set_attr(card, attr, value)
        if attr in KEYWORD_SENTENCE:
            (after.add if value else after.discard)(attr)
            if value:
                on.add(attr)
    if abilities is None:
        if after == before:
            return {"text": None, "notes": notes}
        text = _keyword_text(card.get("Description") or "", _keyword_sentences(before), _keyword_sentences(after), notes)
        return {"text": text, "notes": notes}
    return {"text": "<br>".join(_keyword_sentences(on) + texts), "notes": notes}


def dynamic_text_repair(card: dict, find, counters: bool = False) -> list[str]:
    """FRG-47: cards made before Forge 1.0.9 borrowed abilities (or "rules from") without the text the game fills from them
    (Hannibal Traven's learned actions). Adds the missing DynamicTextAssignments of the cards the card's abilities came
    from, by tag, as compose does now. Never changes the card's rules or its text. counters (a save, FRG-43): also the
    starting values of counters those rules use (DefaultRareAttributes). Returns the donors' names (none: nothing was
    missing)."""
    meta = card.get("_mod") or {}
    refs = [str(s["card"]) for s in meta.get("abilities") or [] if isinstance(s, dict) and s.get("card") not in (None, "")]
    if meta.get("rules_from") not in (None, ""):
        refs.append(str(meta["rules_from"]))
    dyn = list(card.get("DynamicTextAssignments") or [])
    have = {a.get("Tag") for a in dyn}
    added = []
    for ref in dict.fromkeys(refs):
        try:
            donor = find(ref)
        except (KeyError, ValueError):
            continue
        if counters and rare_defaults(card, donor, [card.get(f) for f in ("TriggeredEffects", "Auras", "ActionPlayInformation",
                                                                          "ActivatedAbility", "DynamicTextAssignments")] + [dyn]):
            if donor.get("Name") not in added:
                added.append(donor.get("Name") or ref)
        for a in donor.get("DynamicTextAssignments") or []:
            if a.get("Tag") not in have:
                dyn.append(copy.deepcopy(a))
                have.add(a.get("Tag"))
                if donor.get("Name") not in added:
                    added.append(donor.get("Name") or ref)
    if added:
        card["DynamicTextAssignments"] = dyn
    return added
