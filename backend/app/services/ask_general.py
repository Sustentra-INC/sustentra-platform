"""General questions: the server's checks, and what the separate call is told.

A general answer never comes from the call that reads the engagement. That call may only say that the question is
general; the answer is written by a second call that is given the question and the fixed instructions below and nothing
else, so it has no engagement data to repeat. The server still refuses to make that call for a question that refers to
this engagement, and refuses an answer that states a quantity or a factor, holds a link or names a model or a company that makes one.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection

from backend.app.services import ask_claims

# The app's Glossary page (``components/GlossaryPage.tsx``), word for word; a test keeps the two the same.
GLOSSARY = (
    ("Document typing", "Detecting what a file is · utility bill, contractual instrument, workbook"),
    ("Classification", "Reserved for scope classification: Scope 1/2/3, and within Scope 2, location- vs market-based"),
    ("Gap", "User-facing label for an open finding. Not a separate object"),
    ("Finding", "The object carrying review state, failure cause, impact, disposition"),
    ("Request",
     "Engagement-level client ask. Many-to-many with findings · one request bundles gaps across several review items"),
    ("Main evidence", "Extractable, system-verifiable, links to specific Field_IDs"),
    ("Supportive evidence", "Enters the workpaper, no extraction expected, links to a coarse review area"),
    ("Type review", "The classifier's confidence against the vocabulary threshold"),
    ("Fields extracted", "How many required fields were found inside a typed document"),
)

INSTRUCTIONS = "\n".join([
    "You are Sustentra's AI. Answer one general question about greenhouse-gas accounting or verification: what a term "
    "means, how two methods differ, or which category something belongs to.",
    "You have no information about any company, engagement, site or document, and the answer must not suggest that you "
    "do. Write 'a company', never 'the company' or 'your'.",
    "Rules: plain text, a few short sentences, at most 900 characters. State a figure only when it is well established "
    "in the standards, such as a global warming potential's time horizon or a number of categories. Never state an "
    "emission factor or a quantity of fuel, energy or emissions. No links or web addresses. Never name a model or the "
    "company that made you.",
    "If the question is not about greenhouse-gas accounting or verification, or asks about a particular company's own "
    "records, set answerable to false and leave answer empty.",
    "Where this Glossary of the app has the term, use its meaning:",
    *(f"- {term}: {means}" for term, means in GLOSSARY),
])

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
_THINGS = (r"(?:company|bills?|values?|requests?|documents?|records?|invoices?|files?|facility|facilities|sites?|"
           r"findings?|figures?|data)\b")
# A question that refers to this engagement: our own words for it, a particular thing, what happened, or its state.
_ASKS_ABOUT_US = re.compile(
    r"\b(?:our|ours|we|us|my|mine|their|theirs|its|this|these|those|here|client|engagement|depot|totals?|did)\b"
    r"|\b(?:the|all|any|each|every)\s+(?:[\w-]+\s+){0,3}?(?:" + _THINGS + r"|\blines?\b)"
    r"|\bhow (?:much|many)\b"
    r"|\b(?:is|are|was|were|has|have)\b[^?.]*\b(?:complete|incomplete|missing|accepted|ready|reviewed|verified|approved|"
    r"overstated|understated|misstated|correct|wrong|right|outstanding|higher|lower|done|open)\b"
    r"|\b(?:19|20)\d\d\b|\b(?:last|next)\s+(?:year|month|quarter)\b"
    r"|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b", re.IGNORECASE)
_NAMES_WITH_DIGITS = re.compile(
    r"\bscopes?\s*[123](?:\s*(?:/|,|and|or|&)\s*[123](?![\d.,]))*|\bAR[4-6]\b|\bGWP[-\s]?(?:100\b|20\b)?"
    r"|\bISO\s*14064(?:-[123])?\b|\b(?:CO2e?|CH4|N2O|H2O|SF6|NF3)\b", re.IGNORECASE)
# what no general answer states: a decimal (a factor), or a share or multiple put in words
_A_FINDING = re.compile(r"\d\.\d|\b(?:half|halves|quarter|twice|double|triple)\b|‰", re.IGNORECASE)
_NUMBER_OR_WORD = re.compile(
    r"\d[\d,]*(?:\.\d+)?|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|"
    r"fifty|hundred|thousand|million|billion)\b", re.IGNORECASE)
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


_FILE_NAME = re.compile(r"\.[a-z0-9]{2,5}$")


def _named(text: str, names: Collection[str]) -> str | None:
    """A name of the engagement's that ``text`` holds, whole or by one of its own words, in any case. A file is named
    only by its whole name: the words in it are ordinary ones."""

    held = _folded(text)
    for name in names:
        whole = _folded(name)
        parts = [] if _FILE_NAME.search(whole) else _WORD.findall(whole)
        for wanted in [whole, *parts]:
            if len(wanted) >= 3 and not wanted.isdigit() and wanted not in VOCABULARY and wanted not in _GENERIC \
                    and re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", held):
                return wanted
    return None


def question_refusal(question: str, names: Collection[str]) -> str | None:
    """Why this question may not go to the separate call; None when it may."""

    asked = unicodedata.normalize("NFKC", question)
    if not _TOPIC.search(asked):
        return "The question is not about greenhouse-gas accounting in general."
    if _ASKS_ABOUT_US.search(asked) or _named(asked, names):
        return "The question is about this engagement."
    return None


def answer_refusal(answer: str) -> str | None:
    """Why this answer of the separate call may not be shown; None when it may."""

    said = unicodedata.normalize("NFKC", answer)
    if LINK.search(said):
        return "it holds a link"
    if MODEL_TALK.search(said) or _WHO_MADE.search(said):
        return "it says who or what is behind the assistant"
    bare = _NAMES_WITH_DIGITS.sub(" ", said)
    if _A_FINDING.search(bare) or any(ask_claims.unit_after(bare, m.end()) not in ("", "%") for m in _NUMBER_OR_WORD.finditer(bare)):
        return "it states a quantity or a factor"
    return None
