"""Which fungal loci, other than ITS, a run or study names.

RE2 patterns (DuckDB's regex engine) on case-preserved text, like catalog/rules.py. To add a locus, add a
line here, and references for it in references.py; find.py and the weekly update then count it.
"""


def word(p):
    """p on its own, as written. An underscore, dash or digit boundary such as `soil_LSU_3` counts as a break."""
    return f"(?:(?:^|[^A-Za-z0-9])(?:{p})(?:[^A-Za-z0-9]|$))"


def iword(p):
    return f"(?i:(?:^|[^A-Za-z0-9])(?:{p})(?:[^A-Za-z0-9]|$))"


# locus: (group, patterns)
LOCI = {
    "SSU": ("ribosomal", [
        r"(?:(?:^|[^0-9])18 ?[Ss](?:[^a-z0-9]|$|r))", word("n?SSU|nu-?SSU"), r"(?i:small[ _-]*subunit)",
        # AML1/AML2, NS31/AM1 and the like are the usual primers for arbuscular mycorrhizal fungi
        iword("AML[12]|AMV4.{0,4}|AMDGR|NS31|NS[1-8]|WANDA|nu-?SSU-?[0-9]+.{0,3}|FF390r?|FR1|Fung18S.{0,6}|1391f|EukBr|TAReuk.{0,16}")]),
    "LSU": ("ribosomal", [
        r"(?:(?:^|[^0-9])(?:28|26|25) ?[Ss](?:[^a-z0-9]|$|r))", word("n?LSU|nu-?LSU"), r"(?i:large[ _-]*subunit r)",
        iword("D1[ /_-]*D2|D2[ /_-]*D3|D3[ /_-]*D4|LR[0-9]{1,2}[FR]?|LR0R|LROR|FLR[234]|CTB6|NL[14]|LSU200.{0,4}|LF402F?|nu-?LSU-?[0-9]+.{0,3}|LSUm[AB]r.{0,3}")]),
    "IGS": ("ribosomal", [word("n?r?IGS[12]?"), r"(?i:inter-?genic spacer)"]),
    "rDNA operon": ("ribosomal", [r"(?i:(?:rrna|rdna|ribosomal(?: rna| dna)?)[ _-]*operon|full[ _-]*operon|SSU[ _-]*ITS[ _-]*LSU|ribosomal tandem repeat)"]),
    "mtSSU": ("mitochondrial", [r"(?i:(?:^|[^a-z])(?:mt|mr|mito)[ _-]?SSU|mitochondrial (?:small|SSU))"]),
    "mtLSU": ("mitochondrial", [r"(?i:(?:^|[^a-z])(?:mt|mr|mito)[ _-]?LSU|mitochondrial (?:large|LSU)|(?:^|[^a-z])ML5[/ _-]+ML6)"]),
    "COX1": ("mitochondrial", [word("COX ?-?1|COXI|COI|CO1|cox ?-?1|coxI|coi|co1"), r"(?i:cytochrome (?:c )?oxidase (?:subunit )?(?:1|I)(?:[^0-9IV]|$))"]),
    "CYTB": ("mitochondrial", [word("[Cc][Yy][Tt] ?-?[Bb]|COB|cob"), r"(?i:cytochrome b(?:[^a-z0-9]|$))"]),
    "ATP6": ("mitochondrial", [word("ATP ?-?6|atp ?-?6"), r"(?i:ATP(?:ase|[ _-]synthase)[ _-]subunit[ _-]?6)"]),
    "TEF1": ("protein-coding", [iword("TEF[ _-]?1?[ _-]?(?:a|α|alpha)?|EF[ _-]?1[ _-]?(?:a|α|alpha)?|eEF1a?1?"),
                                r"(?i:elongation[ _-]*factor[ _-]*(?:EF)?[ _-]*(?:1|alpha|α|I(?:[^IV]|$)))"]),
    "RPB1": ("protein-coding", [iword("[fg]?RPB ?-?(?:1|I)[a-z]?")]),
    "RPB2": ("protein-coding", [iword("[fgb]?RPB ?-?(?:2|II)[a-z]?(?:-[0-9]+.{0,3})?"), r"(?i:RNA polymerase II (?:second|subunit 2|subunit B))"]),
    "Beta-tubulin": ("protein-coding", [r"(?i:(?:beta|β|b|ß)[ _-]*tubulin)", iword("TUB ?-?[1245]|benA|Bt2[ab]|BTUB")]),
    "Calmodulin": ("protein-coding", [r"(?i:calmodulin)", word("CaM|cmdA|CMD[56]|CAL-?228F|CAL-?737R")]),
    "Actin": ("protein-coding", [word("ACT-?1|act1|actA|ACT-?512F|ACT-?783R"), r"(?i:(?:^|[^a-z])actin (?:gene|amplicon|region|locus|metabarcod))"]),
    "GAPDH": ("protein-coding", [word("GA?PDH|gapdh|gpd|GPD1?|gpdA")]),
    "Chitin synthase": ("protein-coding", [r"(?i:chitin[ _-]*synthase)", iword("CHS-?(?:1|I)")]),
    "Histone H3": ("protein-coding", [iword("histone[ _-]*(?:H)?3|HH3")]),
    "MCM7": ("protein-coding", [iword("MCM-?7")]),
    "TSR1": ("protein-coding", [iword("TSR-?1")]),
    "TOP1": ("protein-coding", [iword("TOP1|topoisomerase I")]),
    "PGK": ("protein-coding", [iword("PGK1?")]),
    "ApMat": ("protein-coding", [iword("ApMat")]),
    "Mating type": ("protein-coding", [iword("MAT-?1-?[12].{0,3}|mating[ _-]type")]),
    "CYP51 / ERG11": ("resistance and function", [iword("CYP51[ABC]?|ERG11")]),
    "SDH": ("resistance and function", [iword("SDH-?[BCD]")]),
    "FKS": ("resistance and function", [iword("FKS-?[12]")]),
    "Trichothecene genes": ("resistance and function", [iword("TRI ?-?(?:5|8|12)"), r"(?i:trichothecene)"]),
    "Fungal nirK / P450nor": ("resistance and function", [r"(?i:p450nor|fungal (?:denitrification )?(?:nirK|denitrif))"]),
    "Laccase, cellulase, peroxidase": ("resistance and function", [
        r"(?i:laccase|multi-?copper oxidase|cellobiohydrolase|(?:^|[^a-z])cbh-?(?:I|1)(?:[^a-z0-9]|$)|manganese peroxidase|lignin peroxidase|class II peroxidase|GH7)"]),
}
RIBOSOMAL = ("SSU", "LSU")

# Fungi named by group or genus, for studies that never use the word fungus.
FUNGUS_NAME = (
    r"(?i:(?:^|[^a-z])(?:fusari|aspergill|penicilli|trichoderma|colletotrich|candid(?:a|ozym)|cryptococc|saccharomyc|botryt|alternaria"
    r"|zymoseptoria|pyrenophora|puccini|magnaporth|pyricular|verticill|rhizoctoni|malassezi|pneumocyst|batrachochytr|glomer|arbuscular"
    r"|AMF(?:[^a-z]|$)|chytrid|microsporid|nosema|ascomyc|basidiomyc|mucorales|rhizopus|rhizophag|histoplasm|coccidioid|blastomyc"
    r"|trichophyt|erysiph|blumeria|armillari|ganoderm|truffle|diaporth|botryosphaer|xylaria|hypoxyl|neocallimast|ustilag|epichlo"
    r"|beauveri|metarhiz|cordycep|ophiocordycep|entomophthor|sclerotini|cercospor|ramulari|phakopsor|hemilei|monilini|venturi|mycobio|mildew))")
# Gene editing, screens and expression work, which name these genes without sequencing them as markers.
LAB_WORK = r"(?i:mutational scan|mutagenesis|crispr|base edit|barcode sequencing of yeast|two-hybrid|transposon|suppressor|promoter|chip-seq|net-seq|crac-seq|dna repair|chromatin|synthetic biology|metabolic engineering|variant effect|direct rna)"
BACTERIAL = (r"(?i:(?:^|[^0-9])16 ?s(?:[^a-z0-9]|$|r)|(?:^|[^0-9])(?:515|341|799|338|27)f(?:[^a-z]|$)|(?:806|805|785|907|1193|1492|926)r(?:[^a-z]|$)"
             r"|v3[-_ ]?v4|bacteri|prokaryot|archaea)")


def register(con):
    """DuckDB macros: loci(text) lists the loci named, any_locus(text), names_fungus(text), is_lab_work(text), is_bacterial(text)."""
    def q(s):
        return s.replace("'", "''")
    cases = ",".join(f"case when regexp_matches(coalesce(s, ''), '{q('|'.join(p))}') then '{q(k)}' end" for k, (_, p) in LOCI.items())
    con.execute(f"create or replace macro loci(s) as list_filter([{cases}], lambda x: x is not null)")
    every = "|".join(x for _, p in LOCI.values() for x in p)
    for name, p in dict(any_locus=every, names_fungus=FUNGUS_NAME, is_lab_work=LAB_WORK, is_bacterial=BACTERIAL).items():
        con.execute(f"create or replace macro {name}(s) as regexp_matches(coalesce(s, ''), '{q(p)}')")
