"""Write the files that the search page loads, from what prepare_vouchers.py and prepare_studies.py made.

    python prepare_page.py VOUCHERS_DIR SEARCH_DIR STUDIES_DIR FLANKS OUT_DIR [MYCOBLAST]

OUT_DIR gets the page, the search engine, one unindexed segment per region, and the records behind the sequences in slices
of consecutive sequence numbers. A query's matches have similar lengths, so they sit in few slices.

MYCOBLAST is a JSON file of saved MycoBLAST results for the examples, by record. It is not part of this repository.
"""
import base64
import json
import os
import shutil
import subprocess
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "target", "release", "its-search")
ENGINE = os.path.join(HERE, "target", "wasm32-unknown-unknown", "release", "its_search.wasm")
SLICE = 8000  # sequences per file
VALIDATED, TYPE, FUNGARIUM, HAS_ITS1, HAS_ITS2 = 1, 2, 4, 8, 16

EXAMPLES = (  # label, record, and optionally the bases of a sequence that is not a voucher
    ("Whole ITS of a Cortinarius with a temporary code name", "MM101951", None),
    ("ITS2 of a Galerina subceracea type", "MM411398", None),
    ("Trametes versicolor, also found in public samples", "MM936804", None),
)

# Squares of the small place map: a US state or Canadian province, or one of three blocks for everywhere else.
SQUARES = dict(x.split(":") for x in """Alabama:AL|Alaska:AK|Alberta:AB|Arizona:AZ|Arkansas:AR|British Columbia:BC|California:CA|Colorado:CO|Connecticut:CT
Delaware:DE|District of Columbia:DC|Florida:FL|Georgia:GA|Hawaii:HI|Idaho:ID|Illinois:IL|Indiana:IN|Iowa:IA|Kansas:KS|Kentucky:KY|Louisiana:LA|Maine:ME
Manitoba:MB|Maryland:MD|Massachusetts:MA|Michigan:MI|Minnesota:MN|Mississippi:MS|Missouri:MO|Montana:MT|Nebraska:NE|Nevada:NV|New Brunswick:NB
New Hampshire:NH|New Jersey:NJ|New Mexico:NM|New York:NY|Newfoundland and Labrador:NL|North Carolina:NC|North Dakota:ND|Northwest Territories:NT
Nova Scotia:NS|Nunavut:NU|Ohio:OH|Oklahoma:OK|Ontario:ON|Oregon:OR|Pennsylvania:PA|Prince Edward Island:PE|Puerto Rico:PR|Quebec:QC|Rhode Island:RI
Saskatchewan:SK|South Carolina:SC|South Dakota:SD|Tennessee:TN|Texas:TX|Utah:UT|Vermont:VT|Virginia:VA|Washington:WA|West Virginia:WV|Wisconsin:WI
Wyoming:WY|Yukon:YT""".replace("\n", "|").split("|"))
NORTH = {"US", "USA", "United States", "CA", "Canada", "PR", "Puerto Rico"}
EUROPE = set("""Albania|Andorra|Austria|Belarus|Belgium|Bosnia and Herzegovina|Bulgaria|Croatia|Cyprus|Czech Republic|Czechia|Denmark|Estonia|Finland|France|Germany
Greece|Hungary|Iceland|Ireland|Italy|Latvia|Liechtenstein|Lithuania|Luxembourg|Macedonia|Malta|Moldova|Montenegro|Netherlands|North Macedonia|Norway|Poland
Portugal|Romania|Russia|Serbia|Slovakia|Slovenia|Spain|Sweden|Switzerland|Ukraine|United Kingdom|AL|AD|AT|BY|BE|BA|BG|HR|CY|CZ|DK|EE|FI|FR|DE|GR|HU|IS|IE|IT|LV
LI|LT|LU|MK|MT|MD|ME|NL|NO|PL|PT|RO|RU|RS|SK|SI|ES|SE|CH|UA|GB|UK""".replace("\n", "|").split("|"))
ASIA = set("""Afghanistan|Armenia|Azerbaijan|Bangladesh|Bhutan|Brunei|Cambodia|China|Hong Kong|India|Indonesia|Iran|Iraq|Israel|Japan|Jordan|Kazakhstan|Kuwait|Kyrgyzstan|Laos
Lebanon|Malaysia|Maldives|Mongolia|Myanmar|Nepal|North Korea|Oman|Pakistan|Philippines|Qatar|Saudi Arabia|Singapore|South Korea|Sri Lanka|Syria|Taiwan|Tajikistan
Thailand|Turkey|Turkmenistan|United Arab Emirates|Uzbekistan|Viet Nam|Vietnam|Yemen|AF|AM|AZ|BD|BT|BN|KH|CN|HK|IN|ID|IR|IQ|IL|JP|JO|KZ|KW|KG|LA|LB|MY|MV|MN|MM|NP|KP
OM|PK|PH|QA|SA|SG|KR|LK|SY|TW|TJ|TH|TR|TM|AE|UZ|VN|YE""".replace("\n", "|").split("|"))


def square(place):
    """Which square of the place map a place colours. Empty when only the USA or Canada is known, or nothing."""
    if not place or place.lower().startswith(("not ", "missing", "unknown")):
        return ""
    # MycoMap writes "Ohio, US" and GenBank "USA: Ohio, Athens"
    country, _, part = place.partition(":") if ":" in place else (place.split(", ")[-1], "", place)
    if country.strip() in NORTH:
        part = part.split(",")[0].strip()
        return SQUARES.get(part, part if part in SQUARES.values() and part != country else "")
    return "Europe" if country in EUROPE else "Asia" if country in ASIA else "Elsewhere"


def dump(path, rows):
    """A JSON array with one record per line."""
    with open(path, "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in rows) + "\n]\n")


def main(vouchers, source, studies, flanks, out, mycoblast=None):
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    for name in ("index.html", "search.css", "search.js", "worker.js", "logo.png"):
        shutil.copy(os.path.join(HERE, "site", name), out)
    shutil.copy(flanks, os.path.join(out, "data", "flanks.csv"))
    with open(ENGINE, "rb") as f, open(os.path.join(out, "engine.js"), "w") as o:
        o.write(f'const ENGINE = "{base64.b64encode(f.read()).decode()}";\n')
    con = duckdb.connect()
    con.execute(f"create table links as select * from '{source}/links.parquet'")
    results = json.load(open(mycoblast)) if mycoblast else {}
    examples = []
    for label, record, bases in EXAMPLES:
        bases = bases or con.execute(f"select sequence from '{vouchers}/voucher_sequences.parquet' where mm_id = ?", [record]).fetchone()[0]
        examples.append({"label": label, "record": record, "saved": record in results, "fasta": f">{record}\n{bases}"})
    with open(os.path.join(out, "examples.js"), "w") as f:
        f.write(f"const EXAMPLES = {json.dumps(examples, indent=1)};\n")
    for record, saved in results.items():
        with open(os.path.join(out, "data", f"mycoblast-{record}.json"), "w") as f:
            json.dump(saved, f, separators=(",", ":"))
    con.execute(f"""create table records as
        select mm_id as record, name, concat_ws(', ', nullif(state, ''), nullif(country, '')) as place,
               coalesce(observation, '') as observation, coalesce(flags, '') as flags,
               {VALIDATED} * (on_validated_record = 'yes')::int + {TYPE} * is_type::int
                 + {FUNGARIUM} * coalesce(fungarium_specimen = 'yes', false)::int as marks
          from '{vouchers}/voucher_sequences.parquet'
        union all
        select accession, organism, country_and_place, '', '', {TYPE} * (specimen_type_decision = 'Yes')::int
          from '{vouchers}/type_sequences.parquet'""")
    con.execute(f"""create table rows as
        select l.region, l.number, r.* exclude marks,
               marks + {HAS_ITS1} * (r.record in (select record from links where region = 'ITS1'))::int
                     + {HAS_ITS2} * (r.record in (select record from links where region = 'ITS2'))::int as marks
          from links l join records r using (record)""")
    words = {}
    for column in ("name", "place"):
        listed = [x for x, in con.execute(f"select {column} from rows group by 1 order by count(*) desc, 1").fetchall()]
        words[column] = {x: i for i, x in enumerate(listed)}
        dump(os.path.join(out, "data", f"{column}s.json"), [[x, square(x)] for x in listed] if column == "place" else listed)
    for region in ("ITS1", "ITS2"):
        unindexed(os.path.join(source, "work", f"{region}.pieces.tsv"), os.path.join(out, "data", f"{region}-sequences.json"))
        slices = {}
        for number, record, name, place, observation, marks, flags in con.execute(f"""
                select number, record, name, place, observation, marks, flags from rows where region = '{region}'
                 order by number, marks & {TYPE} desc, marks & {VALIDATED} desc, record""").fetchall():
            row = [number, record, words["name"][name], words["place"][place], observation, marks]
            slices.setdefault(number // SLICE, []).append(row + [flags] if flags else row)
        for i, rows in slices.items():
            dump(os.path.join(out, "data", f"{region}-{i}.json"), rows)
    samples, used = from_studies(con, studies, out)
    count = con.execute("select count(distinct record), count(distinct nullif(observation, '')) from rows").fetchone()
    with open(os.path.join(out, "data", "about.json"), "w") as f:
        json.dump({"slice": SLICE, "records": count[0], "specimens": count[1], "samples": samples, "studies": used}, f)


def from_studies(con, studies, out):
    """The sequences of public studies, and the samples each was found in, as pairs of sample and copies."""
    rows = con.execute(f"""select sample, study, coalesce(title, ''), concat_ws(', ', replace(state, 'é', 'e'), case country when 'USA' then 'US' when 'Canada' then 'CA' when 'Mexico' then 'MX' else country end), coalesce(material, ''), coalesce(habitat, ''),
        coalesce(host, ''), coalesce(collected, '') from '{studies}/samples.parquet' order by sample""").fetchall()
    dump(os.path.join(out, "data", "samples.json"), [[*r[:4], square(r[3]), *r[4:]] for r in rows])
    place = {r[0]: i for i, r in enumerate(rows)}
    for region in ("ITS1", "ITS2"):
        numbers = unindexed(os.path.join(studies, f"{region}.pieces.tsv"), os.path.join(out, "data", f"{region}-study-sequences.json"))
        slices = {}
        for bases, sample, copies in con.execute(f"""select sha256(sequence), sample, copies from '{studies}/found.parquet'
                                                      where region = '{region}' order by 1, copies desc, sample""").fetchall():
            slices.setdefault(numbers[bases] // SLICE, {}).setdefault(numbers[bases], []).extend((place[sample], copies))
        for i, found in slices.items():
            dump(os.path.join(out, "data", f"{region}-found-{i}.json"), [[n, *x] for n, x in sorted(found.items())])
    return len(rows), len({r[1] for r in rows})


def unindexed(pieces, path):
    """The packed sequences as base64 in JSON, because an artifact page cannot fetch a binary file. Returns each ID's number."""
    segment = path + ".seg"
    with open(pieces) as i:
        listed = subprocess.run([TOOL, "build", segment, "--no-index"], stdin=i, stdout=subprocess.PIPE, check=True, text=True).stdout
    with open(segment, "rb") as f:
        dump(path, [base64.b64encode(x).decode() for x in iter(lambda: f.read(48000), b"")])
    os.remove(segment)
    return {key: int(number) for key, number in (line.split("\t") for line in listed.splitlines())}


if __name__ == "__main__":
    if len(sys.argv) not in (6, 7):
        sys.exit(__doc__)
    main(*sys.argv[1:])
