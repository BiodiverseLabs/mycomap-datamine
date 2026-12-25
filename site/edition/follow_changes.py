"""Ask MycoMap.org which sequences changed since the live edition's specimens were made, and write them down for the site.

    DATAMINE_KEY=... python follow_changes.py EDITION CHANGES_DIR [SITE]

Meant to run about once a minute. The first time for an edition it asks from the place in MycoMap.org's list that the edition's
files go up to (`changes_after` in its manifest), then from where it stopped. The list is described in docs/sequence-changes.md of
MycoMap.org's code.

CHANGES_DIR gets state.sqlite, with every sequence that changed since the edition was made, and a folder for each time something
did, which `current` points at. The folder holds the changed records alone, cut and numbered as in an edition, and says which of the
edition's records they replace. The site puts it in front of the edition (`with_news` in site/server/src/edition.rs). A record that
didn't change itself is in it too, if the change made it validated, part of another specimen, or gave its observation another place.

What only the daily update brings (update_specimens.py): newly linked iNaturalist and Mushroom Observer observations, which new
sequences are of type specimens, and the counts on the home page.
"""
import contextlib
import datetime
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # python -I leaves it out

SITE = "https://mycomap.org"
PAGE = 1000
# So many changes are a repair of the whole collection. The daily update brings them, and takes less work.
MOST = 100_000
KEPT = 3  # folders. The site may still answer from the one before
GONE = 128  # in `marks`: no record has this sequence any more (site/server/src/edition.rs)
PAGES = {"inat": "https://www.inaturalist.org/observations/", "mo": "https://mushroomobserver.org/"}


def ask(site, key, after):
    """One page of the list, or why there is none now."""
    request = urllib.request.Request(f"{site}/api/sequences/changes?" + urllib.parse.urlencode({"after": after, "limit": PAGE}),
                                     headers={"User-Agent": "datamine-server", "X-DataMine-Key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return json.load(r), None
    except urllib.error.HTTPError as e:
        if e.code == 410:
            return None, "MycoMap.org's list starts later than this edition, so changes wait for the next daily update"
        if e.code in (429, 500, 502, 503, 504):
            return None, "MycoMap.org's list is not ready"
        sys.exit(f"MycoMap.org refused to give its list of changes: status {e.code}")
    except (OSError, ValueError):  # no answer, or half of one
        return None, "MycoMap.org does not answer"


def open_state(path):
    db = sqlite3.connect(path)
    db.executescript("""create table if not exists about (edition text, after text, said text, written int);
        create table if not exists changed (id text primary key, entry text);""")
    return db


def read_new(state, site, key):
    """Reads the list to its end. Each page is kept with the place it goes up to, so nothing is lost when the next one fails."""
    while True:
        page, why = ask(site, key, state.execute("select after from about").fetchone()[0])
        if page is None:
            return why
        with state:
            state.executemany("insert or replace into changed values (?, ?)", ((f"MM{int(x['id'])}", json.dumps(x)) for x in page["changes"]))
            state.execute("update about set after = ?, written = written and ?", (str(page["next"]), not page["changes"]))
        if not page["more"]:
            return "following MycoMap.org's list of changes"


def record(entry, was):
    """A sequence of the list as a row of voucher_sequences.parquet. `was` is its row in the edition, if it has one."""
    from its_anchors import COLUMNS, COMPLEMENT, locate
    from voucher_files import PLACE, SOMETHING_ELSE
    text, yes = lambda field: entry[field] or "", lambda field: "yes" if entry[field] else "no"
    bases = entry["bases"].upper()
    turned = bases.translate(COMPLEMENT)[::-1]
    if was and was["sequence"] == (turned if was["orientation"] == "-" else bases):
        places = {c: was[c] for c in COLUMNS}
    else:
        places = dict(zip(COLUMNS, locate(bases)))
    kind, _, number = text("observation").partition(":")
    if not entry["on_validated_record"] and re.search(SOMETHING_ELSE, ",".join(entry["flags"])):
        entry = entry | dict.fromkeys((*PLACE, "scientific_name"))
    return {
        "mm_id": f"MM{int(entry['id'])}", "length": len(bases), **places, "sequence": turned if places["orientation"] == "-" else bases,
        **{f: text(f) for f in ("name", "genus", "family", "order", "genbank_accession", "observation", "record_number", "validation")}, "flags": ",".join(entry["flags"]),
        "observation_url": PAGES[kind] + number if kind in PAGES and number.isdigit() else "",
        **{f: yes(f) for f in ("on_validated_record", "in_reference_set", "in_blast_db")},
        "record_name": entry["scientific_name"], **{f: entry[f] for f in ("observed_on", "country", "state", "latitude", "longitude")},
        "coordinates_obscured": None if entry["coordinates_obscured"] is None else yes("coordinates_obscured"), "fungarium_specimen": entry["fungarium_specimen"],
        **{f: bool(was and was[f]) for f in ("type_by_accession", "type_by_mycoportal", "is_type")},
        "pilot_core": entry["in_reference_set"] and places["region"] not in ("not located", "5.8S only"),
    }


def places_of_the_others(con, known):
    """Gives the sequences that no validated record lists the place of their observation, as voucher_files.py does. They go by a listed
    sequence of it, and the list of changes may not name them when that one changes, so they join `asked` and `made` here.
    `known` are the ones that came with their record's place (`record_read` in the list)."""
    from voucher_files import PLACE, SOMETHING_ELSE
    con.execute("""create table touched as select distinct observation from (select observation from was semi join asked using (mm_id) union all select observation from made)
        where regexp_matches(observation, '^(inat|mo|mp):')""")
    con.execute("create table others as from was semi join touched using (observation) where on_validated_record = 'no' and mm_id not in (from asked)")
    con.execute("insert into made from others")
    con.execute("insert into asked select mm_id from others")
    con.execute("create table known as select unnest(?::varchar[]) as mm_id", [known])
    listed = lambda rows: f"(select * from {rows} where on_validated_record = 'yes' qualify row_number() over (partition by observation order by substr(mm_id, 3)::bigint) = 1)"
    con.execute(f"create table listed as from {listed('(from made union all by name (from was semi join touched using (observation) where mm_id not in (from asked)))')}")
    con.execute(f"create table before_listed as from {listed('(from was semi join touched using (observation))')}")
    # Without a listed sequence, now or before, only the next daily update can tell more than the edition did.
    for rows, where in (("listed", ""), ("was", "and rows.mm_id = made.mm_id and made.observation not in (select observation from listed union select observation from before_listed)")):
        con.execute(f"""update made set {', '.join(f'"{c}" = rows."{c}"' for c in PLACE)} from {rows} rows
            where rows.observation = made.observation and made.on_validated_record = 'no' and made.mm_id not in (from known) and not regexp_matches(made.flags, '{SOMETHING_ELSE}') {where}""")
    # A record that is no longer validated takes its place with it.
    con.execute(f"""update made set {', '.join(f'"{c}" = null' for c in PLACE)} where on_validated_record = 'no' and mm_id not in (from known)
        and observation in (select observation from before_listed) and observation not in (select observation from listed)""")


def write_changes(edition, entries, work, out):
    """Writes the folder for the site. `entries` are the newest state of every sequence that changed, by ID. Returns how many records it replaces or adds."""
    import duckdb

    import build
    import update_specimens
    from specimens import specimens
    vouchers, now, few = f"{edition}/vouchers", f"{work}/now", f"{work}/few"
    for folder in (now, few, f"{work}/search"):
        os.mkdir(folder)
    for name in ("type_sequences.parquet", "linked_observations.csv"):
        os.symlink(f"{vouchers}/{name}", f"{now}/{name}")
    con = duckdb.connect()
    con.execute(f"create view was as select * from '{vouchers}/voucher_sequences.parquet'")
    con.execute("create table asked (mm_id varchar)")
    con.execute("insert into asked select unnest(?::varchar[])", [list(entries)])
    found = con.execute("select * from was semi join asked using (mm_id)")
    names = [d[0] for d in found.description]
    old = {r["mm_id"]: r for r in (dict(zip(names, row)) for row in found.fetchall())}
    made = [record(x, old.get(i)) for i, x in entries.items() if not x["removed"] and x["in_blast_db"]]
    con.execute("create table made as from was limit 0")
    if made:
        columns = list(made[0])
        con.execute(f"insert into made by name select {', '.join(f'unnest(${n + 1}) as "{c}"' for n, c in enumerate(columns))}", [[r[c] for r in made] for c in columns])
    same = ", ".join(f'"{c}"' for c in made[0]) if made else "*"
    places_of_the_others(con, [i for i, x in entries.items() if x.get("record_read") == "other"])
    # The list may name a sequence with nothing different in it.
    con.execute(f"create table changed as select mm_id from (select {same} from made except select {same} from was semi join asked using (mm_id)) union select mm_id from asked where mm_id not in (select mm_id from made)")
    con.execute(f"""copy (select * exclude (sequence) from was where mm_id not in (select mm_id from asked) union all by name select * exclude (sequence) from made)
        to '{now}/voucher_sequences.parquet' (format parquet)""")

    # One change can make another sequence of the same specimen validated, or move it to another specimen.
    specimens(con, vouchers)
    con.execute("alter table specimens rename to before")
    specimens(con, now)
    con.execute("insert into changed select id from (from specimens except from before) where id not in (select mm_id from changed)")
    con.execute(f"copy (from made semi join changed using (mm_id) union all by name (from was where mm_id in (select mm_id from changed) and mm_id not in (select mm_id from asked))) to '{few}/voucher_sequences.parquet' (format parquet)")
    con.execute(f"copy (from '{vouchers}/type_sequences.parquet' where accession in (select mm_id from changed)) to '{few}/type_sequences.parquet' (format parquet)")

    build.prepare_vouchers.main(few, f"{edition}/flanks.tsv", f"{work}/search", f"{vouchers}/leave_out.txt")
    for region in build.REGIONS:
        os.rename(f"{work}/search/{region}.seg", f"{out}/vouchers.{region}.seg")
    build.voucher_numbers(con, f"{work}/search")
    db = update_specimens.specimen_tables(con, f"{out}/news.sqlite", now)
    replace_in(db, f"{edition}/specimens.sqlite", [r[0] for r in con.execute("select mm_id from changed").fetchall()], build.PART)
    db.commit()
    db.execute("analyze")
    db.close()
    return con.execute("select count(*) from changed").fetchone()[0]


def replace_in(db, edition, changed, part):
    """Numbers the new records and sequences on from the edition's, and lists the edition's records that no longer count, with what is
    then left of the marks of their sequences."""
    db.execute("create table hidden (record integer primary key)")
    db.execute("create temp table changed (id text primary key)")
    db.executemany("insert into changed values (?)", ((i,) for i in changed))
    db.commit()
    db.execute("attach ? as own", (f"file:{edition}?immutable=1",))
    first = db.execute("select coalesce(max(number), -1) + 1 from own.record").fetchone()[0]
    db.execute("update record set number = number + ?", (first,))
    db.execute("update link set number = number + ?, record = record + ?", (part, first))
    for table in ("sequence", "marks"):
        db.execute(f"update {table} set number = number + ?", (part,))
    db.execute("insert into hidden select r.number from changed c join own.record r on r.id = c.id")
    for region, number in db.execute("select distinct l.region, l.number from hidden h join own.link l on l.record = h.record").fetchall():
        left = db.execute("""select json_extract(r.facts, '$.marks') from own.link l join own.record r on r.number = l.record
            where l.region = ? and l.number = ? and l.record not in (select record from hidden)""", (region, number)).fetchall()
        marks = 0 if left else GONE
        for m, in left:
            marks |= m or 0
        db.execute("insert into marks values (?, ?, ?)", (region, number, marks))
    db.commit()
    db.execute("detach own")


def write_down(state, edition, name, changes):
    entries = {i: json.loads(x) for i, x in state.execute("select id, entry from changed")}
    if len(entries) > MOST:
        return f"{len(entries):,} sequences changed, too many to follow, so they wait for the next daily update"
    read = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with tempfile.TemporaryDirectory(dir=changes, prefix=".making-") as work:
        os.mkdir(f"{work}/out")
        with contextlib.redirect_stdout(open(os.devnull, "w")):
            count = write_changes(edition, entries, work, f"{work}/out")
        with open(f"{work}/out/news.json", "w") as f:
            json.dump({"edition": name, "read": read, "records": count}, f)
        target = f"made-{datetime.datetime.now(datetime.UTC):%Y%m%dT%H%M%S%f}"
        os.rename(f"{work}/out", f"{changes}/{target}")
    os.symlink(target, f"{changes}/.next")
    os.replace(f"{changes}/.next", f"{changes}/current")
    for old in sorted(n for n in os.listdir(changes) if n.startswith("made-"))[:-KEPT]:
        shutil.rmtree(f"{changes}/{old}")
    with state:
        state.execute("update about set written = 1")
    print(f"{count:,} specimen records differ from edition {name}")
    return None


def main(edition, changes, site=SITE):
    edition = os.path.realpath(edition)
    with open(f"{edition}/manifest.json") as f:
        manifest = json.load(f)
    name, after = manifest["edition"], manifest.get("changes_after")
    state = open_state(f"{changes}/state.sqlite")
    if state.execute("select edition from about").fetchone() != (name,):
        with state:
            state.execute("delete from about")
            state.execute("delete from changed")
            state.execute("insert into about values (?, ?, '', 1)", (name, after and str(after)))
    if not after or not os.path.exists(f"{edition}/specimens.sqlite"):
        says = f"edition {name} was made before MycoMap.org kept a list of changes"
    else:
        says = read_new(state, site, os.environ.get("DATAMINE_KEY", ""))
        if not state.execute("select written from about").fetchone()[0]:
            says = write_down(state, edition, name, changes) or says
    # Once a minute is too often to say the same.
    if says != state.execute("select said from about").fetchone()[0]:
        print(says)
        with state:
            state.execute("update about set said = ?", (says,))
    state.close()


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    main(*sys.argv[1:])
