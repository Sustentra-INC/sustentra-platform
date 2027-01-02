"""General questions: the server's checks, and what the separate call is told.

A general answer never comes from the call that reads the engagement. That call may only say that the question is
general; the answer is written by a second call that is given the question and the fixed instructions below and nothing
else, so it has no engagement data to repeat. The server still refuses to make that call for a question that refers to
this engagement. The answer comes as statements, like any other: one that states a figure that is not on the fixed list
below (``FIGURES``) for the thing it names, holds a link, or names a model or a company that makes one is left out, and a
second reading holds the rest to the whole list (``LISTED``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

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
    r"fields extracted|commuting|landfill|leas(?:e|es|ed|ing)|transmission|egrid|therms?)\b", re.IGNORECASE)
# a question about this engagement: our own words for it, what happened, or its state (its names: ``_named``). It is
# answered from the lookups instead
_ASKS_ABOUT_US = re.compile(
    r"\b(?:our|ours|we|us|my|mine|this|client|engagement|totals?|did)\b|\bhow (?:much|many)\b"
    r"|\b(?:is|are|was|were|has|have)\b[^?.]*\b(?:complete|incomplete|missing|accepted|ready|reviewed|verified|approved|"
    r"overstated|understated|misstated|correct|wrong|right|outstanding|higher|lower|done|open)\b"
    r"|\b(?:19|20)\d\d\b|\b(?:last|next)\s+(?:year|month|quarter)\b"
    r"|\b(?:january|february|march|april|june|july|august|september|october|november|december)\b", re.IGNORECASE)
_NAMES_WITH_DIGITS = re.compile(
    r"\bscopes?\s*[123](?:\s*(?:/|,\s*(?:and|or)\b|,|and\b|or\b|&)\s*[123](?![\d.,]*\d))*|\bAR[4-6]\b"
    r"|\bGWP[-\s]?(?:100\b|20\b)?|\bISO\s*14064(?:-[123])?\b|\bISO\s*1406[57]\b|\bISAE\s*3(?:000|410)\b|\bSB\s*(?:253|219)\b"
    r"|\b(?:CO2e?|CH4|N2O|H2O|SF6|NF3)\b|\b(?:HFC|HCFC|CFC|R)-?\d+[a-z]*\b", re.IGNORECASE)
_SHARES = re.compile(r"‰|\b(?:half|halves|twice|triple|double(?![-\s]count))\b|\bthirds?\s+of\b|fold\b(?<!manifold)", re.IGNORECASE)
_WORDS = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                     "seventeen eighteen nineteen twenty".split(), 2)}
_WORDS |= {w: n * 10 for n, w in enumerate("thirty forty fifty sixty seventy eighty ninety hundred".split(), 3)}
_WORDS |= {"dozen": 12, "thousand": 1000, "million": 10**6, "billion": 10**9}
_NUMBER_OR_WORD = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|\b(?:twenty[-\s]eight|" + "|".join(_WORDS) + r")s?\b", re.IGNORECASE)

# --- the figures a general answer may state --------------------------------------------------------------------------
# One list for the call, the server and the second reading. A number in a general answer is let through only when an entry
# holds it and ``of`` (what the figure is of) is named in the same statement or one before it, and ``never`` is not in the
# same statement. In which sense it is right is in ``told``, which the second reading holds it to. Add one only with its
# source.
# NOT OPENED by anyone here, so taken on trust: the IPCC assessment reports' own tables, and the text of ISO 14064-3.


@dataclass(frozen=True)
class Figure:
    told: str
    numbers: frozenset[int]
    of: str
    never: str = ""


_CATEGORIES = (  # GHG Protocol, Corporate Value Chain (Scope 3) Standard, 2011, table 5.3: number, name, and how it is written
    ("purchased goods and services", r"purchased\s+goods(?:\s+(?:and|&)\s+services)?"), ("capital goods", r"capital\s+goods"),
    # with what table 5.4 (pages 34 and 41) puts in it by name: the energy lost in transmission and distribution
    ("fuel- and energy-related activities", r"(?:fuel[-\s]+and\s+energy[-\s]+related(?:\s+activities)?|(?:transmission\s+(?:and|&)\s+"
     r"distribution(?:\s+\(T\s*&\s*D\))?|T\s*(?:&|and)\s*D)\s+loss(?:es)?(?:\s+of\s+(?:purchased\s+)?electricity)?)"),
    ("upstream transportation and distribution", r"upstream\s+transport\w*(?:\s+(?:and|&)\s+distribution)?"),
    # page 44: disposal in a landfill is one of its treatments
    ("waste generated in operations", r"(?:waste(?:\s+generated)?(?:\s+in\s+operations)?|waste\s+(?:(?!sold\b)\w+\s+){0,5}landfills?)"),
    ("business travel", r"business\s+travel"), ("employee commuting", r"(?:(?:employees?['’]?|staff)\s+)?commuting(?:\s+by\s+(?:employees|staff))?"),  # page 46
    ("upstream leased assets", r"upstream\s+leased\s+assets"),
    ("downstream transportation and distribution", r"downstream\s+transport\w*(?:\s+(?:and|&)\s+distribution)?"),
    ("processing of sold products", r"processing\s+of\s+sold\s+products"), ("use of sold products", r"use\s+of\s+sold\s+products"),
    ("end-of-life treatment of sold products", r"end[-\s]of[-\s]life(?:\s+treatment)?(?:\s+of\s+sold\s+products)?"),
    ("downstream leased assets", r"downstream\s+leased\s+assets"), ("franchises", r"franchises"), ("investments", r"investments"))
_AR5 = r"(?=.*\b(?:AR5|Fifth\s+Assessment\s+Report)\b)"
_OTHER_REPORT = r"\bAR[1-46]\b|\b(?:first|second|third|fourth|sixth)\s+assessment\b"
_TOLD_GWPS = (
    "28 for methane and 265 for nitrous oxide, each in a sentence of its own that names the Fifth Assessment Report or AR5. "
    "Their limits: both are that report's values over 100 years, without climate-carbon feedback, and not values of any other "
    "report or time span. 28 is for non-fossil methane only, which includes methane from burning fuel, so say non-fossil. "
    "Fossil methane that is released without being burned, such as leaks from natural gas systems, oil wells or coal mines, has "
    "a different number, which must not be stated, and 28 is never said of it or of methane whatever its source. Nitrous oxide "
    "has the one value whatever its source. Neither is a value a company has to use")
_TOLD_SPLIT = "Scope 3's 15 categories, 1 to 8 upstream and 9 to 15 downstream, so 8 upstream and 7 downstream"

FIGURES = (
    # Corporate Accounting and Reporting Standard, revised edition, 2004, chapter 4: three scopes
    Figure("the three scopes", frozenset({3}), r"\bscopes\b"),
    # the same, chapter 6 and appendix D
    Figure("the four types of Scope 1 source: stationary combustion, mobile combustion, process, fugitive", frozenset({4}),
           r"scope\s*1\b"),
    # Scope 3 Standard, 2011, table 5.3: 15 categories, 1 to 8 upstream and 9 to 15 downstream
    Figure(_TOLD_SPLIT, frozenset({15}), r"scope\s*3\b"),
    Figure(_TOLD_SPLIT, frozenset({1, 7, 8, 9, 15}), r"(?=.*(?:scope\s*3\b|categor))(?=.*stream)"),
    *(Figure(f"Scope 3 category {n} is {name}" + (", which the definitions say includes transmission and distribution (T&D) losses"
             if n == 3 else ", which the definitions say includes waste sent to a landfill" if n == 5 else ""), frozenset({n}),
             rf"(?=.*categor)(?=.*\b{written})") for n, (name, written) in enumerate(_CATEGORIES, 1)),
    # Scope 2 Guidance, 2015: there are two methods. Who has to report both is in the definitions, with its condition
    Figure("the two methods of Scope 2, location-based and market-based", frozenset({2}), r"scope\s*2\b|location-based|market-based"),
    # Corporate Standard, chapter 3: the control approach. Of an equity share it is that share, never 100%
    Figure("100% of the emissions of the operations a company controls, under operational or financial control", frozenset({100}),
           r"\bcontrol"),
    # Scope 3 Standard, 2011, chapter 10; ISO 14064-3:2019 and ISAE 3410 have the same two (the ISO text was not opened)
    Figure("the two levels of assurance, limited and reasonable", frozenset({2}), r"\bassurance\b"),
    # Scope 2 Guidance, glossary (greenhouse gases): CO2, CH4, N2O, HFCs, PFCs, SF6, NF3
    Figure("the seven greenhouse gases", frozenset({7}), r"\bgases\b"),
    Figure("a global warming potential's usual span of 100 years", frozenset({100}), r"\bGWP|\bwarm|\btime\s+horizon\b"),
    # by definition: every gas is compared with carbon dioxide
    Figure("carbon dioxide's global warming potential of 1", frozenset({1}), r"(?=.*(?:\bcarbon\s+dioxide\b|\bCO2\b))(?=.*(?:GWP|warming))"),
    # GHG Protocol, IPCC Global Warming Potential Values, version 2.0, August 2024, page 2 (opened): over 100 years AR5 has 28
    # for non-fossil methane, a higher value for fossil methane, and 265 for nitrous oxide; page 1 says which methane is
    # which. That both are without climate-carbon feedback is from the IPCC's own table 8.A.1, which nobody here opened. No
    # Sixth Assessment Report value is here: a correction of October 2025 is reported to change nitrous oxide's.
    Figure(_TOLD_GWPS, frozenset({28}), rf"{_AR5}(?=.*\b(?:methane|CH4)\b)",
           rf"{_OTHER_REPORT}|^(?!.*\bnon-?\s?fossil).*(?:\bfossil\b|\bleak)"),
    Figure(_TOLD_GWPS, frozenset({265}), rf"{_AR5}(?=.*\b(?:nitrous\s+oxide|N2O)\b)", _OTHER_REPORT),
    # Corporate Standard, chapter 3, page 17: "two distinct approaches", the equity share and the control approaches
    Figure("the two approaches to consolidation, equity share and control", frozenset({2}), r"(?=.*\bequity)(?=.*\bcontrol)"),
    # U.S. Energy Information Administration, Glossary, "Therm" (opened): one hundred thousand (100,000) Btu
    Figure("a therm of 100,000 British thermal units (Btu)", frozenset({100_000}), r"\btherms?\b"),
    # Corporate Standard, chapter 10: a rule of thumb about the part of the organization being verified, not a requirement
    Figure("5% for materiality, said to be a rule of thumb about the part of the organization being verified, never a "
           "requirement", frozenset({5}), r"(?=.*\bmaterial)(?=.*\b(?:often|common\w*|usual\w*|typical\w*|rule\s+of\s+thumb)\b)"),
)
_OF = tuple((f.numbers, re.compile(f.of, re.IGNORECASE | re.DOTALL), re.compile(f.never, re.IGNORECASE | re.DOTALL) if f.never else None)
            for f in FIGURES)

# What a general answer may say besides those figures, each with the document it is from, opened and read. The call is told
# these and the second reading holds the answer to them. Add one only with its source.
DEFINITIONS = tuple(said for said, _ in (
    ("Scope 1 is direct emissions: from sources the company owns or controls, such as boilers, furnaces, vehicles and "
     "chemical production in its own equipment.", "Corporate Standard, chapter 4"),
    ("Scope 2 is indirect emissions from the generation of purchased or acquired electricity, steam, heat or cooling the "
     "company consumes. They physically occur where the energy is generated.", "Scope 2 Guidance, glossary; Corporate Standard, chapter 4"),
    ("Scope 3 is all other indirect emissions in the company's value chain, upstream and downstream: a consequence of its "
     "activities, from sources it does not own or control.", "Corporate Standard, chapter 4; Scope 3 Standard, glossary"),
    ("Under the Corporate Standard a company reports Scope 1 and Scope 2 at a minimum, and Scope 3 is optional. A company that "
     "reports under the Scope 3 Standard accounts for all Scope 3 emissions and discloses and justifies what it leaves out.",
     "Corporate Standard, chapter 4; Scope 3 Standard, chapter 6"),
    ("Upstream emissions are from goods and services a company buys or acquires; downstream emissions are from goods and "
     "services it sells.", "Scope 3 Standard, chapter 5"),
    ("Direct carbon dioxide from burning biomass (biogenic) is not included in Scope 1 and is reported separately.",
     "Corporate Standard, chapter 4"),
    ("Stationary combustion is burning fuel in fixed equipment such as boilers and furnaces. Mobile combustion is burning fuel "
     "in transport such as cars, trucks, trains, ships and aircraft. Process emissions come from making or processing "
     "materials and chemicals, such as cement. Fugitive emissions are intentional or unintentional releases that are not "
     "physically controlled, such as leaks from joints and seals, and refrigerant leaks from cooling equipment.",
     "Corporate Standard, chapter 4 and glossary"),
    ("The location-based method reflects the average emissions intensity of the grids where the electricity is used, mostly "
     "with grid-average factors. It can be applied in all locations.", "Scope 2 Guidance, sections 1.5 and 4.1"),
    ("The market-based method reflects the electricity a company chose to buy, or its lack of choice, with factors from "
     "contractual instruments that meet the Scope 2 Quality Criteria.", "Scope 2 Guidance, sections 1.5 and 4.1"),
    ("Contractual instruments are contracts for energy sold with attributes about its generation, or for those attributes "
     "alone: energy attribute certificates such as renewable energy certificates (RECs) and guarantees of origin, direct "
     "contracts, and supplier-specific emission rates.", "Scope 2 Guidance, section 1.5 and glossary"),
    ("The residual mix is what is left of an area's energy generation after contractual instruments have been claimed. It can "
     "give a factor for a company without such instruments in the market-based method.", "Scope 2 Guidance, glossary"),
    ("A company with any operations in markets that offer product or supplier-specific data through contractual instruments "
     "reports Scope 2 both ways, location-based and market-based, and labels each. A company with operations only in markets "
     "without such data reports one result, the location-based one.", "Scope 2 Guidance, sections 1.5.1 and 7.1"),
    ("Organizational boundaries set which operations a company counts, by equity share or by control, which is either "
     "operational or financial. Operational boundaries set which direct and indirect emissions of those operations are counted.",
     "Corporate Standard, chapters 3 and 4"),
    ("Equity share: a company accounts for emissions by its share of equity in the operation.", "Corporate Standard, chapter 3"),
    ("Control approach: a company accounts for all the emissions of operations it controls, and none of those it owns an "
     "interest in but does not control. Operational control is full authority to introduce and carry out the operating "
     "policies at the operation. Financial control is the ability to direct its financial and operating policies to gain "
     "economic benefit from it.", "Corporate Standard, chapter 3"),
    ("A base year is a past year that emissions are compared with over time. A company chooses one with verifiable data and "
     "says why it chose it, and recalculates it when the company's structure or the method changes significantly.",
     "Corporate Standard, chapter 5; Scope 3 Standard, chapter 9"),
    ("The principles of the accounting are relevance, completeness, consistency, transparency and accuracy.",
     "Corporate Standard, chapter 1"),
    ("An emission factor turns a unit of activity data, such as fuel used, into emissions.", "Corporate Standard, glossary"),
    ("A global warming potential compares the warming effect of one unit of a gas with one unit of carbon dioxide. Carbon "
     "dioxide equivalent (CO2e) expresses different gases on that common basis.", "Corporate Standard, glossary"),
    ("The gases are carbon dioxide, methane, nitrous oxide, hydrofluorocarbons, perfluorocarbons, sulfur hexafluoride and "
     "nitrogen trifluoride.", "Scope 2 Guidance, glossary (greenhouse gases)"),
    ("In Scope 3, fuel- and energy-related activities are what Scope 1 and Scope 2 leave out of the fuels and energy a company "
     "buys: producing and transporting them, and, reported by the end user, the energy lost on the way to it in the "
     "transmission and distribution system (T&D losses). A utility that owns that system has the losses in its own Scope 2.",
     "Scope 3 Standard, table 5.4, page 34, and chapter 5, pages 41 and 42"),
    ("Employee commuting, or commuting for short, is a Scope 3 category: employees travelling between their homes and their "
     "worksites in vehicles the company does not own or control. Business travel is a category of its own: employees travelling "
     "for business in vehicles owned or operated by others.", "Scope 3 Standard, chapter 5, page 46"),
    ("Waste generated in operations is a Scope 3 category: others disposing of and treating the waste of the company's own "
     "operations in their facilities, such as in a landfill or by incineration, recycling or composting. Waste treated in the "
     "company's own facilities is in Scope 1 and Scope 2. Products it sold, once thrown away, are in the category for "
     "end-of-life treatment of sold products.", "Scope 3 Standard, chapter 5, pages 44 and 49"),
    ("Leased vehicles and other leased assets, for the company that leases and uses them: under operational control, fuel burned "
     "in them is Scope 1 and purchased electricity used in them is Scope 2. Under equity share or financial control it is the "
     "same for a finance or capital lease, and for an operating lease they are in Scope 3, as upstream leased assets. A company "
     "that can show it has no operational control of an asset under an operating lease may report it in Scope 3, if it "
     "discloses and justifies that.", "Scope 3 Standard, appendix A, pages 124 and 125; Corporate Standard, chapter 4, pages 31 and 32"),
    ("eGRID is the U.S. Environmental Protection Agency's (EPA) Emissions & Generation Resource Integrated Database: data on the "
     "environmental characteristics of almost all electric power generated in the United States. Its total output emission "
     "rates are an example of grid-average factors for the location-based method.",
     "EPA, epa.gov/egrid, opened 1 January 2027; Scope 2 Guidance, table 6.2"),
    ("ISO 14064-3 is an assurance standard of the International Organization for Standardization: a specification with guidance "
     "for validating and verifying greenhouse gas assertions. Assurance standards set requirements on how the assurer works.",
     "Scope 3 Standard, chapter 10, pages 116 and 117 (the ISO text was not opened)"),
    ("Verification is an independent assessment of how reliable, complete and accurate an inventory is. A materiality "
     "threshold is often used to decide whether an error or omission is a material discrepancy; it is not a size below which "
     "sources may be left out.", "Corporate Standard, chapter 10 and glossary"),
    ("Assurance is limited or reasonable. Limited assurance is less rigorous and gives a negative opinion (the assurer is not "
     "aware of a material change needed); reasonable assurance is more rigorous and gives a positive opinion.",
     "Scope 3 Standard, chapter 10"),
))
# all a general answer is held to, by the id a statement names: as the call and the second reading get it
LISTED = {**{f"figure:{n}": told for n, told in enumerate(dict.fromkeys(f.told for f in FIGURES), 1)},
          **{f"definition:{n}": said for n, said in enumerate(DEFINITIONS, 1)},
          **{f"glossary:{n}": f"{term}: {means}" for n, (term, means) in enumerate(GLOSSARY, 1)}}

INSTRUCTIONS = "\n".join([
    "You are Sustentra's AI. Answer one general question about greenhouse-gas accounting or verification: what a term "
    "means, how two methods differ, or which category something belongs to.",
    "You have no information about any company, engagement, site or document, and the answer must not suggest that you "
    "do. Write 'a company', never 'the company' or 'your'.",
    "Answer in a few short statements, one sentence each, the direct reply first. text: the sentence, in plain words, without "
    "ids. refs: the ids of the entries below it uses. needs: the numbers (from 1) of the statements without which it would "
    "give a wrong idea, otherwise empty. At most 900 characters in all.",
    "State no number, in digits or in words, other than the figures below, each only in the sense its entry gives and with "
    "what it is of named in the same sentence. Leave every other number out: no other year, threshold, percentage or "
    "count, no value from another assessment report, no emission factor and no quantity. If the question asks for a figure "
    "that is not below, set answerable to false.",
    "You may explain in your own words, but say nothing of what is required, and of whom, beyond the entries, and keep every "
    "condition they give. Where the Glossary of the app has the term, use its meaning.",
    "No links. Never name a model or the company that made you.",
    "If the question is not about greenhouse-gas accounting or verification, or asks about a particular company's own "
    "records, set answerable to false and leave statements empty.",
    *(f"- {ref}: {said}" for ref, said in LISTED.items()),
])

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


def _named(text: str, names: Collection[str]) -> bool:
    """Whether ``text`` holds a name of the engagement's: whole, or one of its own words written as a name."""

    held = _folded(text)
    words = {re.sub(r"['’]s$", "", w.casefold()) for w in _WORD.findall(text)[1:] if w[0].isupper()}
    for name in names:
        whole = _folded(name)
        if len(whole) >= 3 and whole not in VOCABULARY | _GENERIC and not whole.isdigit() \
                and re.search(rf"(?<!\w){re.escape(whole)}(?!\w)", held):
            return True
        if words & {w.casefold() for w in _WORD.findall(name) if len(w) >= 3} - VOCABULARY - _GENERIC:
            return True
    return False


def question_refusal(question: str, names: Collection[str]) -> tuple[str, str] | None:
    """Why this question may not go to the separate call, as (the rule's short name, why); None when it may."""

    asked = unicodedata.normalize("NFKC", question)
    if not _TOPIC.search(asked):
        return "general_other_subject", "The question is not about greenhouse-gas accounting in general."
    if _ASKS_ABOUT_US.search(asked) or _named(asked, names):
        return "general_about_engagement", "The question is about this engagement."
    return None


def _value(token: str) -> float:
    word = token.lower().replace(",", "")
    if word[0].isdigit():
        return float(word)
    return 28 if word.startswith("twenty") and word != "twenty" else _WORDS[word.removesuffix("s") if word not in _WORDS else word]


def problems(text: str, before: str) -> list[str]:
    """The rules one statement of a general answer breaks. ``before``: the statements before it."""

    said = unicodedata.normalize("NFKC", text)
    out = []
    if LINK.search(said):
        out.append("general_link")
    if MODEL_TALK.search(said) or _WHO_MADE.search(said):
        out.append("general_names_a_model")
    bare = _NAMES_WITH_DIGITS.sub(lambda m: " " * len(m[0]), re.sub(r"^\s*\d{1,2}[.)]\s", "", said))
    if _SHARES.search(bare) or any(ask_claims.unit_after(bare, m.end()) not in ("", "%") for m in _NUMBER_OR_WORD.finditer(bare)):
        out.append("general_quantity")
    elif any(not any(_value(m[0]) in numbers and of.search(f"{before} {said}") and not (never and never.search(said))
                     for numbers, of, never in _OF) for m in _NUMBER_OR_WORD.finditer(bare)):
        out.append("general_unlisted_figure")
    return out
