"""What a table of the company's workbook is about: stationary equipment, vehicles, or not said.

A fleet's diesel is not the diesel burned in stationary equipment, and a wrong company number is worse than an empty one.
So a text is judged by what it names, and anything it leaves open stays open:

* ``STATIONARY`` / ``VEHICLES``: it names one of them ("Emergency generator", "Delivery vans");
* ``MIXED``: it names both ("Fleet backup"), or a vehicle beside a word that may make it something else ("Truck wash");
* ``UNKNOWN``: it has a word this list does not know ("Zamboni", "ESG data request"). By itself that is no doubt: only
  beside something else that points to vehicles (``rules._Reader.verdict``);
* ``NEUTRAL``: only words any fuel table has ("Fuel use by facility, 2025"), the company's facilities and fuels.

``settle`` takes the levels of a cell from the nearest (its row's category) to the farthest (its sheet's name); the first
that names one decides. What a sentence only excludes, sends elsewhere or says of a delivery is not what a table is about.
Pure: no I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

STATIONARY, VEHICLES, MIXED, UNKNOWN, NEUTRAL = "stationary", "vehicles", "mixed", "unknown", "neutral"

_VEHICLE = re.compile(
    r"\b(?:vehicles?|fleets?|(?:on|off)[ -]?(?:road|highway)|trucks?|cars?|vans?|autos?|automobiles?|automotive|bus(?:es)?|"
    r"forklifts?|tractors?|motor pools?|motorcycles?|transport(?:ation)?|mobile|aircraft|vessels?|locomotives?|vin|odometer|"
    r"mileage|miles|mpg|plates?|drivers?|vehicular|reefers?|trailers?|pick-?ups?|sedans?|suvs?|minivans?|semis?(?!-)|non-?road|lorr(?:y|ies)|"
    r"haulage|hgvs?|lgvs?|couriers?|(?:snow ?)?plows?|ambulances?|tankers?|material handling|hauling|freight|transit|rolling stock|rail|marine|boats?|planes?|jets?|road|roadway|loaders?|excavators?|"
    r"landscaping|lawn ?mowers?|mowers?|golf carts?|distance|make ?(?:/|and|&|\+)? ?model|sales reps?|"
    r"ford|chevy|chevrolet|gmc|toyota|honda|freightliner|peterbilt|kenworth|f-?[1-6]50|"
    r"wex|fleetcor|comdata|fuel ?cards?|gas station|filling station|service station|motor fuels?|retail fuel|travel)\b|\((?:mi|km)\)")
_EQUIPMENT = re.compile(
    r"\b(?:stationary|stat|boilers?|generators?|gensets?|gen|furnaces?|heaters?|heating|ovens?|kilns?|dryers?|turbines?|burners?|"
    r"incinerators?|emergency|standby|backup|fire pumps?|chp|cogeneration|hvac)\b")
_WORD = re.compile(r"[a-z0-9]+")
_NEUTRAL = frozenset("""
    a actual activity address all amount amounts an and annual annually as at basis bill billed billing bills breakdown burned
    burnt by calc calculation calculations calculator calendar category ch4 co2 co2e comb combustion company complete
    consumed consumption corporate cy data date delivered deliveries delivery detail details direct each ef emission emissions
    end energy entire equipment facilities facility factor factors figures final first for from fuel fuels full fy gas gases
    ghg global greenhouse group grand id ids in input inputs inventory invoice invoices is it kg leased list litres liters
    location locations log logs main meter metered meters metric month monthly months mt mtco2e n2o no non number numbers of
    office offices oil on one only operations operational our output outputs overall owned page part period plant plants
    purchased purchases quantities quantity quarter quarterly q1 q2 q3 q4 raw reading readings record records report reported
    reporting result results s1 scope section sheet site sites source sources start stationary sub subtotal sum summary
    supplier suppliers tab table tables tco2e the therm therms this to ton tonnes tons total totals type types unit units us
    usage use used utility volume warehouse warehouses warming we wide with year yearly years building buildings
    gallon gallons gal mmbtu btu kwh mwh gj mj scf ccf mcf cubic feet foot dth dekatherm dekatherms
    jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august september october
    november december name number
    accounting audit bookkeeping burn calcs carbon check client combined compilation copy dashboard draft ehs environmental env esg
    export final footprint form general gl go green information info internal ledger line list management master master metrics
    net new note notes old operation order org organisation organization overview pack performance preliminary provided
    purchase register request requests response review revised schedule sheet1 statement statements stats submission survey
    sustainability template utilities tracker tracking tracked v1 v2 v3 version workbook working workings worksheet collection
""".split())
# a sentence, not a label: it has a verb or a function word a table's name has not, or a full stop
_SENTENCE = re.compile(r"\b(?:is|are|was|were|be|been|from|by|see|has|have|per|includ\w+|report\w+ (?:on|in|under)|calculated|"
                       r"based|deliver\w+|bought|purchased|shown|taken|exclud\w+|except\w*|not)\b|\.$")
_LEFT_OUT = re.compile(r"\b(?:exclud\w*|except\w*|excl|not|no(?!\.? ?\d)|see|without|other than|net of|apart from)\b.*$|\bnon-?\s?(?!road)[a-z]+")
# "generators not included": all of the phrase is left out
_LEFT_OUT_BEFORE = re.compile(r"[^,:-]*\b(?:(?:is|are) )?(?:excluded|omitted|not (?:included|shown|counted|covered))\s*$")
_ELSEWHERE = re.compile(r"\b(?:tab|sheet|worksheet|separate\w*|elsewhere)\b")
_DELIVERY = re.compile(r"\b(?:(?:deliver\w*|sent|brought|supplied|shipped) (?:by|in|via|from) (?:\w+ ){0,2}(?:trucks?|vehicles?|tankers?|couriers?)|"
                       r"by (?:tank(?:er)? )?truck|(?:tank(?:er)? )?trucks?\b.{0,12}\bdeliver\w*|tank(?:er)? trucks?|tankers? deliver\w*)\b")
_BOTH = re.compile(r"\b(?:facilities|buildings|sites|plants|offices|warehouses)(?: and | & |/)(?:\w+ )?$|"
                   r"^(?: and | & |/)(?:\w+ )?(?:facilities|buildings|sites|plants|offices|warehouses)\b")
_BY_LINE = re.compile(r"^(?:prepared|compiled|reviewed|completed|updated|submitted|created|approved) (?:by|on)\b|"
                      r"^(?:reporting |inventory )?(?:period|year|date)\b")
# alone, a word for moving goods, not for the fuel a building burns
_MOVING = re.compile(r"^(?:delivery|deliveries|shipping|lawn|yard|leased?)$")
# a table of the whole inventory, or of all its fuel: vehicles may be in it
_BROAD = re.compile(r"\b(?:summary|summaries|overall|combined|scope 1|inventory|direct|totals?|all|dashboard|overview|footprint)\b")


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate({0x2082: "2", 0x2084: "4"})
    return " ".join(text.casefold().replace("–", "-").replace("—", "-").split())


def is_sentence(text: str) -> bool:
    clean = norm(text)
    return _SENTENCE.search(clean) is not None or len(_WORD.findall(clean)) > 8


def stated(text: str) -> str:
    """The text without what it only excludes, sends elsewhere or says of a delivery."""

    kept: list[str] = []
    for part in re.split(r"(?<=[a-z]{3})\.(?:\s|$)|[;:()]", norm(text)):
        part = _LEFT_OUT_BEFORE.sub(" ", part)
        both = _VEHICLE.search(part) and _EQUIPMENT.search(part)  # "vehicles / generators are listed elsewhere": which is?
        if part.strip() and not (not both and _ELSEWHERE.search(part) and not re.search(r"\bthis\b", part) and is_sentence(part)):
            kept.append(_DELIVERY.sub(" ", _LEFT_OUT.sub(" ", part)))
    return " ".join(" , ".join(kept).split()).strip(" ,-:")


class Topics:
    """Judges texts for one engagement: its facilities' and fuels' own names say nothing about a table."""

    def __init__(self, names: Iterable[str], fuels: Iterable[str]) -> None:
        self.words: set[str] = set()
        self.pairs: set[tuple[str, str]] = set()
        whole: set[str] = set()
        for name in names:
            words = self._words(norm(name))
            self.words |= set(words)
            self.pairs |= set(zip(words, words[1:], strict=False))
            whole.add(norm(name))
        self.whole = [re.compile(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])") for n in sorted(whole, key=len, reverse=True) if n]
        self.fuels = re.compile("|".join(rf"(?<![a-z0-9]){re.escape(f)}(?![a-z0-9])" for f in sorted(
            fuels, key=len, reverse=True)))
        self._known: dict[tuple[str, bool], str] = {}

    @staticmethod
    def _words(text: str) -> list[str]:
        return [{"street": "st", "avenue": "ave", "road": "rd"}.get(w, w) for w in _WORD.findall(text)]

    def _own_names_out(self, text: str) -> str:
        """The text without a facility's name, or two words of one together ("Fleet St" of "Fleet Street Office")."""

        for name in self.whole:
            text = name.sub(" ", text)
        found = list(_WORD.finditer(text))
        words = self._words(text)
        for n in reversed(range(len(words) - 1)):
            if (words[n], words[n + 1]) in self.pairs and {words[n], words[n + 1]} - _NEUTRAL:
                text = text[:found[n].start()] + " " * (found[n + 1].end() - found[n].start()) + text[found[n + 1].end():]
        return text

    def of(self, text: str, *, note: bool = False) -> str:
        """What a label says; ``note``: a sentence below a title, which can name the equipment or raise a doubt, no more."""

        key = (text, note)
        if key not in self._known:
            self._known[key] = self._of(text, note)
        return self._known[key]

    def _of(self, text: str, note: bool) -> str:
        if _BY_LINE.search(norm(text)):
            return NEUTRAL
        clean = self.fuels.sub(" ", self._own_names_out(stated(text)))
        vehicles, equipment = list(_VEHICLE.finditer(clean)), list(_EQUIPMENT.finditer(clean))
        if vehicles and equipment:
            said = MIXED  # "Truck heaters", "Fleet backup": either
        elif equipment:
            said = STATIONARY
        else:
            left = [w for w in _WORD.findall(_VEHICLE.sub(" ", clean)) if not self._plain(w)]
            if _MOVING.match(norm(clean)):
                said = MIXED
            elif vehicles:
                after = [w for w in _WORD.findall(clean[vehicles[-1].end():]) if not self._plain(w)]
                both = _BOTH.search(clean[:vehicles[0].start()]) or _BOTH.search(clean[vehicles[-1].end():])
                said = MIXED if after or both else VEHICLES
            else:
                # a heading of the whole inventory names the company, which no list here knows
                said = UNKNOWN if left and not re.search(r"\binventory\b|\bghg\b|\bgreenhouse\b", clean) else NEUTRAL
        if note:
            return {VEHICLES: MIXED, UNKNOWN: NEUTRAL}.get(said, said)
        return said

    def _plain(self, word: str) -> bool:
        return word in _NEUTRAL or word in self.words or word.isdigit() or len(word) == 1 or re.fullmatch(
            r"(?:fy|cy|sheet)?\d+[a-z]{0,2}", word) is not None


def is_broad(text: str) -> bool:
    return _BROAD.search(norm(text)) is not None


def settle(levels: Sequence[str]) -> str:
    """The first level, nearest first, that names one of the two; else the doubt a level leaves, else ``NEUTRAL``."""

    doubt = NEUTRAL
    for said in levels:
        if said in (STATIONARY, VEHICLES):
            return said
        if said == MIXED or (said == UNKNOWN and doubt == NEUTRAL):
            doubt = said
    return doubt


def worst(said: Iterable[str]) -> str:
    """What several texts of one level say together: both kinds is ``MIXED``."""

    seen = set(said)
    if MIXED in seen or {STATIONARY, VEHICLES} <= seen:
        return MIXED
    return next((s for s in (VEHICLES, STATIONARY, UNKNOWN) if s in seen), NEUTRAL)
