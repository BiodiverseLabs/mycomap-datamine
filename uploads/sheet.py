"""Read the sample sheet of a pool, and match it to the FASTQ files, one for each well.

The sheet is MycoMap's index sheet: tab-separated, with SampleID, PrimerPool, FwIndex, FwPrimer, RvIndex and RvPrimer. A SampleID is
PLATE.POSITION-WELL-SAMPLE, such as ONT01.05-E01-Oak3. Four more columns are read when they are there:

    Sample         what was sampled. Wells with the same name are replicates of each other
    Replicate      its number
    ReplicateKind  extraction or PCR
    WellRole       sample, blank or mock

Without them the sample is taken from the SampleID, and wells named Empty, Blank, Negative or NTC are taken as blanks. The report says
that this was assumed.
"""
import csv
import re
from collections import Counter, namedtuple

NEEDED = ("SampleID",)
ROLES, KINDS = ("sample", "blank", "mock"), ("", "extraction", "PCR")
NAME = re.compile(r"(?P<plate>[^.\s]+)\.(?P<position>\d+)-(?P<well>[A-H]\d\d)-(?P<sample>.+)")
BLANK = re.compile(r"(empty|blank|negative|ntc|water)([ _-]?\d+)?", re.I)
Well = namedtuple("Well", "id plate position well sample replicate kind role assumed file")


def plain(name):
    """The name as it is in a file name, where spaces and other signs may have become underscores."""
    return re.sub(r"[^a-z0-9.-]+", "_", name.lower())


def read(path, files):
    """(wells, problems, notes). files: names of the FASTQ files. A pool with problems is not processed."""
    problems, notes = [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f, delimiter="\t")
        fields = {(x or "").strip().lower().replace(" ", "").replace("_", ""): x for x in rows.fieldnames or ()}
        if any(x.lower() not in fields for x in NEEDED):
            return [], ["The sheet has no SampleID column. It must be tab-separated, with the column names in its first line."], notes
        rows = [r for r in rows if any((v or "").strip() for v in r.values() if isinstance(v, str))]

    def cell(row, name):
        return (row.get(fields.get(name.lower())) or "").strip()

    stems = {}
    for name in files:
        stem = re.sub(r"\.(fastq|fq)(\.gz)?$", "", name.replace("\\", "/").rsplit("/", 1)[-1], flags=re.I)
        if plain(stem) in stems:
            problems.append(f"Two files have the same name: {stem}")
        stems[plain(stem)] = name
    wells, seen, assumed = [], set(), Counter()
    for r in rows:
        id_ = cell(r, "SampleID")
        if not id_:
            problems.append("A line of the sheet has no SampleID.")
            continue
        if plain(id_) in seen:
            problems.append(f"{id_} is in the sheet twice.")
            continue
        seen.add(plain(id_))
        parts = NAME.fullmatch(id_)
        plate, position, well, named = parts.group("plate", "position", "well", "sample") if parts else ("", "", "", id_)
        role, kind, replicate = cell(r, "WellRole").lower(), cell(r, "ReplicateKind"), cell(r, "Replicate")
        kind = {"pcr": "PCR"}.get(kind.lower(), kind.lower())
        guessed = not role
        if role and role not in ROLES:
            problems.append(f"{id_}: WellRole is {role!r}. It can be {', '.join(ROLES)}.")
        if kind not in KINDS:
            problems.append(f"{id_}: ReplicateKind is {kind!r}. It can be extraction or PCR.")
        if guessed:
            role = "blank" if BLANK.fullmatch(named) else "sample"
            assumed[role] += 1
        file = stems.pop(plain(id_), None)
        wells.append(Well(id_, plate, position, well, cell(r, "Sample") or named, replicate, kind, role, guessed, file))
    if not wells:
        problems.append("The sheet lists no wells.")
    if stems:
        problems += [f"{name} is not in the sheet." for name in sorted(stems.values())]
    if not any(w.file for w in wells):
        problems.append("No file belongs to a well of the sheet.")
    if n := sum(not w.file for w in wells):
        notes.append(f"{n} wells of the sheet have no file, so no reads.")
    if assumed["blank"]:
        notes.append(f"{assumed['blank']} wells were taken as blanks because of their names. The sheet has no WellRole for them.")
    repeated = Counter(w.sample for w in wells if w.role == "sample")
    if "replicatekind" not in fields and any(n > 1 for n in repeated.values()):
        notes.append("Wells with the same sample name were taken as replicates. The sheet doesn't say whether they are extractions or PCRs.")
    return wells, problems, notes
