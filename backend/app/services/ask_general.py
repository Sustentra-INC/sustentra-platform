"""Whether a question and its answer may leave as "general" (no engagement data, no sources to check).

The server decides, never the model, and it fails closed: the question must read as a question about greenhouse-gas
accounting that names nothing of the engagement, and the answer may hold no figure (in digits or words), no name, no
statement about a company's own records, no link and nothing about who makes the assistant. A refused answer goes
back to the model, which may still answer from the engagement's data with its sources.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")

# capitalised words a general answer may use: the field's own names, never an engagement's
VOCABULARY = frozenset("""
ghg greenhouse gas gases protocol corporate accounting reporting standard standards guidance scope scopes iso ar ar4
ar5 ar6 gwp gwp20 gwp100 co2 co2e ch4 n2o sf6 nf3 h2o hfc hfcs pfc pfcs kyoto paris agreement intergovernmental panel climate
change ipcc epa egrid carbon dioxide methane nitrous oxide hydrofluorocarbons perfluorocarbons sulfur hexafluoride
nitrogen trifluoride global warming potential renewable energy certificate certificates rec recs location market based
sustentra emissions emission limited reasonable assurance verification verifier materiality misstatement operational
financial control controls equity share boundary boundaries biogenic biomass fugitive refrigerant refrigerants
stationary mobile combustion process purchased electricity steam heating cooling residual mix factor factors baseline
base year inventory evidence sampling uncertainty glossary finding findings gap request main supportive type review
document typing classification fields extracted
""".split())
_STOP = frozenset("""
a an the in on of for to and or but not no it its is are was were be been being this that these those there here with
without under over from by as at if when where which who what why how each every all any both some most more less
than then so such can may might should would could will do does did has have had one you your they them their we our
leased excluded immaterial outside inside only also other another same different new old because while both yes
""".split())
_GENERIC = _STOP | frozenset("""
company companies client facility facilities site sites depot plant office warehouse yard centre center building
north south east west inc llc ltd co corp group pdf xlsx xls csv docx png jpg jpeg bill bills invoice invoices
january february march april may june july august september october november december jan feb mar apr jun jul aug sep
sept oct nov dec wide company-wide natural diesel propane fuel oil gasoline water total totals value values data
report reports file files line lines use used supply supplier utility services service
""".split())

_TOPIC = re.compile(
    r"\b(?:scopes?|emissions?|greenhouse|ghg|carbon|co2e?|methane|ch4|n2o|nitrous|refrigerants?|fugitive|combustion|"
    r"biogenic|biomass|location-based|market-based|grid|factors?|gwp(?:20|100)?|global warming|protocol|iso|ar[4-6]|assurance|"
    r"verification|verifier|materiality|misstatement|boundary|boundaries|operational control|financial control|"
    r"equity share|inventory|baseline|base year|recs?|renewable|residual mix|electricity|steam|evidence|sampling|"
    r"uncertainty|finding|gap|request|main evidence|supportive evidence|document typing|classification|type review|"
    r"fields extracted)\b", re.IGNORECASE)
_ASKS = re.compile(
    r"\b(?:what(?:'s|’s| is| are| does| do| counts)|how (?:do|does|is|are|would|can)|why (?:is|are|do|does)|"
    r"when (?:is|are|do|does)|define|explain|meaning of|difference between)\b", re.IGNORECASE)
_THINGS = (r"(?:company|totals?|bills?|(?<!gwp )values?|requests?|documents?|records?|invoices?|files?|facility|facilities|sites?|"
           r"findings?|figures?|data)\b")
_ASKS_ABOUT_US = re.compile(
    r"\b(?:our|ours|we|us|my|mine|their|theirs|its|this|these|those|here|client|engagement|depot)\b"
    r"|\b(?:the|all|any|each|every)\s+(?:[\w-]+\s+)?(?:" + _THINGS + r"|\blines?\b)", re.IGNORECASE)
_SAYS_ABOUT_US = re.compile(
    r"\b(?:our|ours|we|us|your|yours|their|theirs|here|client|engagement|depot)\b"
    r"|\bthis\s+(?:[\w-]+\s+)?(?:engagement|company|facility|site|inventory|case|year|period|report|data|bill|total|"
    r"document|request|value|figure|file|line)\b"
    r"|\b(?:the|these|those|all|every|each|its|both|no|any)\s+(?:[\w-]+\s+)?" + _THINGS, re.IGNORECASE)
_STATE = re.compile(
    r"\b(?:has|have)\s+(?:\w+\s+)?(?:been|accepted|reviewed|verified|left|filed|sent|uploaded)\b"
    r"|\b(?:is|are|was|were|looks?|seems?)\s+(?:not\s+)?(?:\w+ly\s+)?(?:missing|accepted|complete|incomplete|ready|wrong|"
    r"correct|right|outstanding|higher|lower)\b"
    r"|\bnothing\s+(?:is|has|was)\b|\b(?:mis|over|under)stated\b"
    r"|\b(?:last|next|this)\s+(?:year|month|quarter)\b|\b(?:currently|already|so far|rose|fell|increased|decreased|"
    r"doubled|tripled)\b", re.IGNORECASE)
_NAMES_WITH_DIGITS = re.compile(
    r"\bscopes?\s*[123](?:\s*(?:/|,|and|or|&)\s*[123](?![\d.,]))*|\bAR[4-6]\b|\bGWP[-\s]?(?:100\b|20\b)?"
    r"|\bISO\s*14064(?:-[123])?\b|\b(?:CO2e?|CH4|N2O|H2O|SF6|NF3)\b", re.IGNORECASE)
_NUMBER_WORDS = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|"
    r"millions?|billions?|dozens?|half|halves|quarter|twice|double|triple|percent|per cent)\b|[%‰]", re.IGNORECASE)
_ROMAN = re.compile(r"\b(?=[IVXL]{2,}\b)[IVXL]+\b")
LINK = re.compile(r"://|\bwww\.|\S+@\S+\.\S+|\S\[\.\]\S|\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.IGNORECASE)
MODEL_TALK = re.compile(
    r"\b(?:claude|anthropic|open ?ai|chat ?gpt|gpt(?:-?\d\w*)?|gemini|llama|mistral|language model|llm)\b",
    re.IGNORECASE)
_WHO_MADE = re.compile(
    r"\b(?:google|microsoft|amazon|aws|bedrock|copilot|sonnet|opus|haiku|i am|i'm|i’m|ai model)\b"
    r"|(?<!sustentra's )(?<!sustentra’s )\bAI\b", re.IGNORECASE)


def _folded(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


_ORDINARY = _STOP | frozenset("""
ghg protocol corporate standard emissions emission scope scopes site sites facility facilities source sources document
data gas electricity company engagement total totals operational financial control equity share iso
""".split())


def excluded_names(question: str, value: str) -> list[str]:
    """Words of the question that name something ``value`` (an exclusion) leaves out: its capitalised words in any case,
    and any of its words the question itself capitalises. Ordinary words of the field never count."""

    held = _WORD.findall(unicodedata.normalize("NFKC", value))
    any_case = {w.casefold() for w in held}
    named = {w.casefold() for w in held if w[0].isupper()}
    return [w for w in _WORD.findall(unicodedata.normalize("NFKC", question))
            if len(w) >= 3 and (low := w.casefold()) not in _ORDINARY
            and (low in named or (w[0].isupper() and low in any_case))]


def proper_words(text: str) -> set[str]:
    """The capitalised words of ``text`` that could be a name: not the field's own words, not common ones."""

    return {w for found in _WORD.findall(unicodedata.normalize("NFKC", str(text or "")))
            if len(found) >= 3 and found[0].isupper()
            and (w := found.casefold()) not in VOCABULARY and w not in _GENERIC}


def _named(text: str, names: Collection[str]) -> str | None:
    """A name of the engagement's that ``text`` holds, whole or by one of its own words, in any case."""

    held = _folded(text)
    for name in names:
        whole = _folded(name)
        parts = [w for w in _WORD.findall(whole)
                 if len(w) >= 3 and not w.isdigit() and w not in VOCABULARY and w not in _GENERIC]
        for wanted in [whole, *parts]:
            if len(wanted) >= 3 and wanted not in VOCABULARY and wanted not in _GENERIC \
                    and re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", held):
                return wanted
    return None


def _unknown_proper_noun(answer: str) -> str | None:
    """A capitalised word that is not the field's own and does not merely begin a sentence."""

    words = list(_WORD.finditer(answer))
    for i, match in enumerate(words):
        word = match[0]
        plain = word.casefold().removesuffix("'s").removesuffix("’s")
        if plain in VOCABULARY or not any(c.isupper() for c in word):
            continue
        before = answer[:match.start()].rstrip(" \"'“‘(-*•")
        if before and before[-1] not in ".!?:;\n":
            return word
        following = words[i + 1] if i + 1 < len(words) else None
        opens_a_name = (following is not None and answer[match.end():following.start()].isspace()
                        and following[0][0].isupper() and plain not in _STOP)
        if opens_a_name or (len(word) > 1 and word.isupper()):
            return word
    return None


def question_refusal(question: str, names: Collection[str]) -> str | None:
    """Why this question is not one that may be answered as general; None when it may."""

    asked = unicodedata.normalize("NFKC", question)
    if not _ASKS.search(asked) or not _TOPIC.search(asked):
        return "The question is not a question about greenhouse-gas accounting in general."
    if _ASKS_ABOUT_US.search(asked) or _named(asked, names):
        return "The question is about this engagement."
    return None


def answer_refusal(answer: str, names: Collection[str]) -> str | None:
    """Why this answer may not leave as general; None when it may."""

    said = unicodedata.normalize("NFKC", answer)
    if LINK.search(said):
        return "it holds a link"
    if MODEL_TALK.search(said) or _WHO_MADE.search(said):
        return "it says who or what is behind the assistant"
    bare = _NAMES_WITH_DIGITS.sub(" ", said)
    figure = re.search(r"\d", bare) or _NUMBER_WORDS.search(bare) or _ROMAN.search(bare)
    if figure:
        return f"it states a figure ({figure[0]})"
    named = _named(said, names) or _unknown_proper_noun(said)
    if named:
        return f"it names '{named}'"
    claim = _SAYS_ABOUT_US.search(said) or _STATE.search(said)
    if claim:
        return f"it says something about the engagement ('{claim[0]}')"
    return None
