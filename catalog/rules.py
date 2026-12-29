"""Text rules that decide what a run or study says about its marker.

All patterns are RE2 (DuckDB's regex engine). They are applied to the original,
case-preserved text, because "ITS" and the English word "its" differ only by case.
"""

from pathlib import Path

# Common fungal ITS primers, 5'->3'. Presence of the sequence counts as naming ITS.
ITS_PRIMER_SEQS = {
    "ITS1F": "CTTGGTCATTTAGAGGAAGTAA",
    "ITS1": "TCCGTAGGTGAACCTGCGG",
    "ITS2": "GCTGCGTTCTTCATCGATGC",
    "ITS3": "GCATCGATGAAGAACGCAGC",
    "ITS4": "TCCTCCGCTTATTGATATGC",
    "ITS5": "GGAAGTAAAAGTCGTAACAAGG",
    "fITS7": "GTGARTCATCGAATCTTTG",
    "gITS7": "GTGARTCATCGARTCTTTG",
    "ITS86F": "GTGAATCATCGAATCTTTGAA",
    "5.8S-Fun": "AACTTTYRRCAAYGGATCWCT",
    "ITS4-Fun": "AGCCTCCGCTTATTGATATGCTTAART",
}
_IUPAC = {"R": "[AGR]", "Y": "[CTY]", "W": "[ATW]"}


def _seq_regex(seq):
    return "".join(_IUPAC.get(base, base) for base in seq)


_PRIMERS = "|".join(_seq_regex(s) for s in ITS_PRIMER_SEQS.values())

ITS = "|".join([
    r"(?i:(^|[^a-z])r?its[ _-]?[12]([^0-9]|$))",               # ITS1, its-2, rITS2
    r"(?i:[fg]its[79])",                                       # fITS7, gITS7, fITS9
    r"(?i:(^|[^a-z])its[1-9][ _-]?(f|r|fun|kyo|ngs|mun|catta|oof)[0-9]?([^a-z]|$))",
    r"(?i:(^|[^a-z])its(3|4|5|9|86f)([^0-9a-z]|$))",           # primer names
    r"(?i:internal[ _-]+transcribed)",
    r"(?i:5\.8s[ _-]?fun)",
    r"(^|[^A-Za-z])r?ITS([^A-Za-z]|$)",                        # upper case only
    r"(^|[_\-.0-9])its([_\-.0-9]|$)",                          # its between punctuation: soil_its_3
    r"[_\-.0-9][Ii]ts \|",                                     # a name ending in _its or _Its
    r"\| its \|",                                              # an attribute that is just "its"
    f"(?i:{_PRIMERS})",
])

FUNGAL = r"(?i:fung[aiu]|mycobio|mycorrh|(^|[^a-z])(asco|basidio)mycot|(^|[^a-z])(yeasts|yeast (communit|divers)|mushrooms?|lichens?)([^a-z]|$))"

# Markers other than ITS. AMF studies often use 18S, so 18S here does not mean "not fungal".
OTHER_MARKER = "|".join([
    r"(^|[^0-9])(16|18|12|23|28) ?[Ss]([^a-z0-9]|$|r)",
    r"(?i:(^|[^a-z0-9])v[1-9][ _-]{0,3}v?[1-9]([^0-9a-z]|$))",
    r"(^|[^A-Za-z0-9])V4([^0-9A-Za-z]|$)",
    r"(?i:(^|[^0-9])(515|341|799|338|27)f([^a-z]|$)|(806|805|785|907|1193|1492|926)r([^a-z]|$))",
    r"(^|[^A-Za-z])(COI|CO1|LSU|SSU|rbcL|trnL|amoA|nifH|nirK|nirS|nosZ|D1/?D2)([^A-Za-z]|$)",
    r"(?i:cytochrome (c )?oxidase)",
    r"(?i:GTG[YC]CAGC[MA]GCCGCGGTAA)",                          # 515F sequence
])

# ITS is also used for plants, corals' algae, nematodes, ticks and oomycetes.
NON_FUNGAL_ITS = (
    r"(?i:symbiodini|symbiodinium|zooxanth|cladocopium|durusdinium|breviolum"
    r"|nemabiome|strongyl|helminth|trichostrong|haemonch"
    r"|pollen|plant[ _-]+its|its2?[ _-]+plant|plant dna metabarcod"
    r"|oomycet|phytophthora|pythium|(^|[^a-z])ticks?([^a-z]|$)|ixodes)"
)

# Amplicon studies of viruses and engineered genes mention yeast or fungi but hold no ITS.
NOT_MARKER_STUDY = r"(?i:sars-?cov|sars-related|coronavirus|covid-?19 (surveil|sequenc)|deep mutational|base edit|crispr|yeast (surface )?display)"

# Studies of the microbes on or around a host, whose runs carry the host's name as organism.
ENVIRONMENTAL = r"(?i:microb|rhizo|endophy|soil|litter|(^|[^a-z])roots?([^a-z]|$)|phyllo|wood|lichen|mycob|ferment)"

FULL_LENGTH = r"(?i:full[ _-]?(length )?its|full[ _-]length[^|]{0,40}its|its1-?f?[^a-z0-9]{1,12}its4([^0-9]|$)|its5[^a-z0-9]{1,12}its4([^0-9]|$)|its1-5\.8s-its2)"
REGION_ITS2 = r"(?i:its3|[fg]its[79]|its86f|its9([^0-9]|$)|5\.8s[ _-]?fun|58a[12]f|GCATCGATGAAGAACGCAGC|TCCTCCGCTTATTGATATGC|its2 (region|amplicon|sequenc|rrna|rdna))"
REGION_ITS1 = r"(?i:its1[ _-]?f|CTTGGTCATTTAGAGGAAGTAA|its1 (region|amplicon|sequenc|rrna|rdna))"
NAMES_ITS1 = r"(?i:(^|[^a-z])its[ _-]?1([^0-9]|$))"
NAMES_ITS2 = r"(?i:(^|[^a-z])its[ _-]?2([^0-9]|$))"

# A run filed as something other than amplicons (RNA-Seq, WGS) that says it holds fungi: its organism is just "Fungi" or an uncultured
# fungus, or it is an environmental sample named for fungi. Few runs fit, and their reads decide. For NCBI's columns, once register() has run.
SAYS_FUNGI = r"""(mbases <= 1000 and (regexp_matches(coalesce(organism, ''),
    '(?i)^(fungi|fungal sp\.?|uncultured (fung|asco|basidio|glomero|mycorrh|yeast).*|(asco|basidio|glomero|mucoro)mycota)$')
  or (regexp_matches(coalesce(organism, ''), '(?i)metagenom') and is_fungal(concat_ws(' | ', library_name, sample_name)))))"""
# Runs that no label gives away, found by opening them: a run number a line, with where it was found.
FOUND_RUNS = Path(__file__).resolve().parent / "found_runs.csv"


def found_runs(path=None):
    """SQL for the runs of found_runs.csv."""
    return f"(select run from read_csv('{path or FOUND_RUNS}', header=true, all_varchar=true))"


ALL = {
    "is_its": ITS,
    "is_fungal": FUNGAL,
    "is_other_marker": OTHER_MARKER,
    "is_non_fungal_its": NON_FUNGAL_ITS,
    "is_not_marker_study": NOT_MARKER_STUDY,
    "is_environmental": ENVIRONMENTAL,
    "_full": FULL_LENGTH,
    "_r2": REGION_ITS2,
    "_r1": REGION_ITS1,
    "_n1": NAMES_ITS1,
    "_n2": NAMES_ITS2,
}


def register(con):
    """Create one DuckDB macro per rule, plus its_region(text)."""
    for name, pattern in ALL.items():
        con.execute(
            f"create or replace macro {name}(s) as "
            f"regexp_matches(coalesce(s, ''), '{pattern.replace(chr(39), chr(39) * 2)}')"
        )
    # A few submitters gave an email address as the name of their center.
    con.execute("create or replace macro not_email(s) as case when not regexp_matches(s, '[^ @]@[^ @]+[.][A-Za-z]') then s end")
    # Others wrote one in their study's description, which is published too.
    con.execute("create or replace macro hide_emails(s) as regexp_replace(s, '[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)+', '[email address removed]', 'g')")
    # The ITS2 primer sits at the end of ITS1, so "ITS1F/ITS2" is an ITS1 amplicon.
    con.execute("""create or replace macro its_region(s) as case
        when _full(s) then 'ITS1-5.8S-ITS2'
        when _r1(s) and _r2(s) then 'unclear'
        when _r2(s) then 'ITS2'
        when _r1(s) then 'ITS1'
        when _n1(s) and _n2(s) then 'unclear'
        when _n2(s) then 'ITS2'
        when _n1(s) then 'ITS1'
        when is_its(s) then 'not stated' end""")
