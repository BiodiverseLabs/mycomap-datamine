"""Write the files that the search page loads, from what prepare_vouchers.py made.

    python prepare_page.py VOUCHERS_DIR SEARCH_DIR FLANKS OUT_DIR

OUT_DIR gets the page, the search engine, one unindexed segment per region, and the records behind the sequences in slices
of consecutive sequence numbers. A query's matches have similar lengths, so they sit in few slices.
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
    ("ITS2 of the Russula persobria type", "MM258288", None),
    ("ITS2 from public studies of dead wood and roots", "DM 16dc 49e6 d469",
     "AATTCTCAACCCCTCCAGCTTTTGCGAGTTGTGATGGGGCTTGGATATGGGGGCTTGCGGGTCTTTACTGATGTAAAGGTCAGCTCTCCTGAAATACATTAGCGGAACCGTTTGCAG"
     "TCCCGTCACTAGTGTGATAATTATCTACACTGTGATGATTGCTCTCTGACTAGTTCAGCTGCTAATCGTCCGTTATGGACAATGTTTAATGAACT"),
)


def dump(path, rows):
    """A JSON array with one record per line."""
    with open(path, "w") as f:
        f.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":"), ensure_ascii=False) for r in rows) + "\n]\n")


def main(vouchers, source, flanks, out):
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    for name in ("index.html", "worker.js", "logo.png"):
        shutil.copy(os.path.join(HERE, "site", name), out)
    shutil.copy(flanks, os.path.join(out, "data", "flanks.csv"))
    with open(ENGINE, "rb") as f, open(os.path.join(out, "engine.js"), "w") as o:
        o.write(f'const ENGINE = "{base64.b64encode(f.read()).decode()}";\n')
    con = duckdb.connect()
    con.execute(f"create table links as select * from '{source}/links.parquet'")
    examples = []
    for label, record, bases in EXAMPLES:
        bases = bases or con.execute(f"select sequence from '{vouchers}/voucher_sequences.parquet' where mm_id = ?", [record]).fetchone()[0]
        examples.append({"label": label, "fasta": f">{record}\n{bases}"})
    with open(os.path.join(out, "examples.js"), "w") as f:
        f.write(f"const EXAMPLES = {json.dumps(examples, indent=1)};\n")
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
        dump(os.path.join(out, "data", f"{column}s.json"), listed)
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
    count = con.execute("select count(distinct record), count(distinct nullif(observation, '')) from rows").fetchone()
    with open(os.path.join(out, "data", "about.json"), "w") as f:
        json.dump({"slice": SLICE, "records": count[0], "specimens": count[1]}, f)


def unindexed(pieces, path):
    """The packed sequences as base64 in JSON, because an artifact page cannot fetch a binary file."""
    segment = path + ".seg"
    with open(pieces) as i:
        subprocess.run([TOOL, "build", segment, "--no-index"], stdin=i, stdout=subprocess.DEVNULL, check=True)
    with open(segment, "rb") as f:
        dump(path, [base64.b64encode(x).decode() for x in iter(lambda: f.read(48000), b"")])
    os.remove(segment)


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
