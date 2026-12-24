"""Names as people write them: institutions, which the archive holds mostly in capitals, and species."""
import re

KEEP = set("""USDA UNAM INRS ARS A&M UC US USGS MPG USACE U.S. IPN A.C. UF ERDC MSU KSU IRBV SUNY CSIC ETH NYU NASA FPL OSU IFAS UTHSC LLC UNC IRDA JMF AAFC A&T INRA CRREL
    UCLA UCR INRAE HAREC JCVI IFA CREC UT UFZ MWA CABI HSU CUNY LANL CNRS NISC USFWS NIG FU EPA BARC NCSU UGA HKU SZN CSIRO NRCC NMSU NCAUR CBMA JGI NZFRI UW SA CV CAS NRCAN WSL
    NIH SFGF FDA CCME SCRDC UVM UQAT ENCB ENES FS NC BC USA UK DOE II III IV IRHS VI ICA AREC FEL MMPRNT AZ ND ZRC CICESE IPICYT NJAU CINVESTAV UABC
    UNH NOAA UBC UMN IRD NRC UCSD MIT CIIDIR INECOL CICY KAUST UTEP LSU""".split())
SMALL = set("OF DE AND THE FOR AT DEL LA LOS DO DU DES EL ET IN ON Y DEGLI DI SUR EN VOOR ZU".split())
SPOKEN = {"ST", "ST.", "DR", "DR.", "MT", "MT.", "NGS"}  # no vowels, but not initials
WHOLE = {"TGEN": "TGen", "JGI": "Joint Genome Institute (JGI)"}


def center(name):
    if not name or re.fullmatch(r"SUB\d+", name):  # the number of a submission, not a name
        return None
    if name in WHOLE or name.upper() != name:
        return WHOLE.get(name, name)

    def word(m):
        w = m[0]
        if w in KEEP or re.search(r"\d", w) or len(w) > 1 and w not in SPOKEN and not re.search("[AEIOUYÀ-Ý]", w):
            return w
        if w in SMALL and m.start():
            return w.lower()
        return re.sub(r"(?<![A-Za-zÀ-ÿ'’])[^\W\d_]", lambda c: c[0].upper(), w.lower())
    return re.sub(r"[^\s,()/;-]+", word, name).replace("Mcmaster", "McMaster").replace("Mcgill", "McGill")


def plain(species):
    """A species name without its authors, and with one way to write a subspecies: "claricolor Fr." is "claricolor". Provisional names stay as they are.

    Takes the name with or without its genus."""
    if "'" not in species and "sensu" not in species:
        species = re.sub(r"(?<=[a-zë]) (\(?[A-ZÀ-Ý]|&).*$", "", species)
    return re.sub(r" ssp\. ", " subsp. ", species)
