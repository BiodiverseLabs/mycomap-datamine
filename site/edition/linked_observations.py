"""Asks mycomap.org which Mushroom Observer observations are the same collection as an iNaturalist one, and writes linked_observations.csv.

    python linked_observations.py voucher_sequences.parquet linked_observations.csv

The links are public: either site states them, or MycoMap found the same photo or a mention in the notes. Needs duckdb."""
import csv, json, sys, time, urllib.request
import duckdb

src, out = sys.argv[1:]
ids = [r[0] for r in duckdb.sql(rf"""select distinct n::bigint from (
    select regexp_extract(observation, '^mo:(\d+)$', 1) as n from '{src}' union all
    select regexp_extract(record_number, '(?i)MO-?([1-9]\d{{2,6}})(?:\D|$)', 1) from '{src}' where not regexp_matches(coalesce(observation, ''), '^(inat|mo):')) where n <> '' order by 1""").fetchall()]
links = {}
for i in range(0, len(ids), 1000):
    url = "https://mycomap.org/api/inat-mo-links?mo=" + ",".join(map(str, ids[i:i + 1000]))
    for x in json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mycomap-datamine"}), timeout=60))["links"]:
        links[x["inat"], x["mo"]] = [str(x[k]).lower() for k in ("fromInat", "fromMo", "fromPhotos", "fromMoNotes")]
    time.sleep(1)
with open(out, "w", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["inat", "mo", "from_inat", "from_mo", "from_photos", "from_mo_notes"])
    w.writerows([*k, *links[k]] for k in sorted(links))
print(f"{len(ids)} Mushroom Observer observations, {len(links)} links")
