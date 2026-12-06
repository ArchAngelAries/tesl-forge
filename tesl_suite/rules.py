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
TRIGGER_LABEL = {"Summon": "Summon", "LastGasp": "Last Gasp", "Deathrattle": "Last Gasp", "WhenCardPreparesAttack": "When it attacks",
                 "Slay": "Slay", "Pilfer": "Pilfer", "WhenCardEntersBoard": "When a creature is summoned", "WhenPlayerTurnStarts": "Start of your turn", "WhenPlayerTurnEnds": "End of your turn"}
VALUE_LABEL = {"HealthLoss": "Damage", "HealthGain": "Healing", "NumTokens": "How many", "NumCards": "How many cards", "Value": "Amount",
               "StackCount": "Times applied"}
STAT_LABEL = {"Attack": "Power change", "MaxHealth": "Health change", "ManaCost": "Cost change", "Health": "Health change"}


def _walk(o, path, out, attr_name=None):
    if isinstance(o, dict):
        if o.get("ValueMethod") == "Constant" and isinstance(o.get("ConstantValue"), (int, float)) and o.get("ConstantValue"):
            if not any("Weight" in str(p) for p in path):
                label = VALUE_LABEL.get(str(path[-1]), str(path[-1])) if path else "Amount"
                out.append({"path": path + ["ConstantValue"], "value": o["ConstantValue"], "label": label, "type": "number"})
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


def copy_rule_attrs(card: dict, source: dict) -> None:
    """Give `card` the rule attributes of `source` (the game's default where `source` has none). An attribute is added only
    when `source` has more than the default: actions, items and supports don't carry NumAttacksPerTurn."""
    have = {a.get("Name"): a.get("Value") for a in card.get("EntityAttributes") or []}
    attrs = {a.get("Name"): a.get("Value") for a in source.get("EntityAttributes") or []}
    for name, (default, _, _) in RULE_ATTRS.items():
        value = attrs.get(name, default)
        if isinstance(value, int) and value > default:
            _set_attr(card, name, value)
        elif isinstance(have.get(name), int) and have[name] > default:   # its own extra goes; a Double card's 0 stays
            _set_attr(card, name, default)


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
        if len(pat.findall(text)) == 1:
            text = pat.sub(str(abs(new)), text)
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
        fx, refs, first_act, first_play, mech, summons = [], [], None, None, [], 0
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
            if kind == "attr":
                _set_attr(card, item["Name"], item["Value"])
            elif kind == "activated":
                if first_act is None:
                    first_act = donor.get("ActivatedAbility") or {}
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
            fx += [r for r in donor.get("CardFxRelations") or [] if r not in fx]
            refs += [r for r in donor.get("CardReferences") or [] if r not in refs]
            mech += [m for m in donor.get("MechanicsEntries") or [] if m.get("MechanicType") not in [x.get("MechanicType") for x in mech]]
            t = re.sub(r"\s+", " ", donor.get("Description") or "").strip()
            if donor.get("Name") and card.get("Name"):
                t = t.replace(donor["Name"], card["Name"])      # "When Fiery Imp attacks" -> the new card's name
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
            if t and t not in texts:
                texts.append(t)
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
