"""The sampled sites behind the Places page, for an edition that has 18S, 28S and other loci beside ITS.

places.json of an ITS edition is made elsewhere, from the same tables and by the same rules. This counts the sites and states again
from the samples of both catalogs, so that a sample with several loci counts once, and keeps the rest of that file: the outlines, the
land of each biome, and the worked example, which is about ITS2.

A material at a site is [material, samples, those that can show ITS1, those that can show ITS2, [[study, the same counts], ...],
samples by month, first year, last year, then samples with ITS, 18S, 28S and any other locus]. The counts of a study go on the same way:
[study, all, ITS1, ITS2, ITS, 18S, 28S, other].
"""
import collections
import csv
import os

from geo import COVERED, HUMAN_ELSEWHERE, xy

MATS = ["Soil", "Roots and rhizosphere", "Leaves", "Wood and stems", "Litter", "Seeds, fruit and flowers", "Animals", "Water and sediment", "Air", "Not stated"]
GROUP = {"soil": 0, "root": 1, "rhizosphere soil": 1, "root and soil": 1, "leaf": 2, "stem or bark": 3, "wood": 3, "dead wood": 3, "litter": 4, "seed": 5, "fruit": 5, "flower": 5, "pollen": 5,
         "sediment": 7, "water": 7, "biofilm or mat": 7, "snow or ice": 7, "air": 8}
LAB_ANIMALS = {"Mus musculus", "Rattus norvegicus", "Rattus rattus"}
# A country or state center is a geocoder's stand-in, not a sampling site.
COUNTRIES = [(39.8283, -98.5795), (37.0902, -95.7129), (39.5, -98.35), (38.0, -97.0), (39.76, -98.5), (40.0, -100.0), (39.78, -100.45),
             (56.1304, -106.3468), (60.0, -95.0), (60.0, -96.0), (62.0, -96.0), (61.0, -98.0), (23.6345, -102.5528), (23.0, -102.0), (19.0, -102.0),
             (9.7489, -83.7534), (10.0, -84.0), (8.538, -80.7821), (9.0, -80.0), (18.2208, -66.5901), (18.25, -66.5), (71.7069, -42.6043), (72.0, -40.0),
             (-14.235, -51.9253), (-10.0, -55.0), (-38.4161, -63.6167), (-34.0, -64.0), (-35.6751, -71.543), (-30.0, -71.0), (4.5709, -74.2973), (4.0, -72.0),
             (-9.19, -75.0152), (-10.0, -76.0), (-1.8312, -78.1834), (-2.0, -77.5), (-16.2902, -63.5887), (-17.0, -65.0), (6.4238, -66.5897), (8.0, -66.0),
             (-32.5228, -55.7658), (-33.0, -56.0), (-23.4425, -58.4438), (-23.0, -58.0), (4.8604, -58.9302), (5.0, -59.0), (3.9193, -56.0278), (4.0, -56.0), (3.9339, -53.1258), (4.0, -53.0)]
HOME = ("USA", "Canada", "Mexico")  # the outlines, the sites and the biomes cover these. Every other country is one row among the states
COUNTS = ["any", "ITS1", "ITS2", "ITS", "18S", "28S", "other"]
TERMS = "country, state, lat, lon, location_quality, sample_role, setting, habitat, material, material_group, host_kingdom, host_species, collected_from, collected_precision, biome, region_group"


def state_centers():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "state_centres.csv")) as f:
        return [(float(r["latitude"]), float(r["longitude"])) for r in csv.DictReader(f) if r["state"] != "DC"]


def setting_of(r):
    """Why a sample says nothing about what grows in the place on the map, or "outdoors"."""
    animal = r["material_group"] == "Animal or human"
    if r["sample_role"] in ("negative", "mock") or r["sample_role"] == "mixed" and r["named_control"]:
        return "control"
    if r["region_group"] == HUMAN_ELSEWHERE or animal and (r["host_kingdom"] == "human" or r["host_species"] in LAB_ANIMALS):
        return "people and lab animals"
    if "greenhouse or laboratory" in (r["setting"], r["habitat"]):
        return "greenhouse or lab"
    if "indoor" in (r["setting"], r["habitat"]) or r["material_group"] == "Food, feed and waste" or r["material"] == "dust or surface":
        return "indoors, food and waste"
    return "outdoors"


def location_of(r, states):
    if r["location_quality"] == "coordinates in doubt":
        return "conflicts with the stated country"
    if r["location_quality"] not in ("submitter's coordinates", "recovered coordinates") or r["lat"] is None or r["lon"] is None:
        return "none given"
    for name, centers in (("country centre", COUNTRIES), ("state centre", states)):
        if any(abs(r["lat"] - a) <= .012 and abs(r["lon"] - b) <= .012 for a, b in centers):
            return name
    return "usable"


def samples(con, its, loci, its_runs=None):
    """One row for each sample and study with what it can show: from the runs of the list `its_runs`, or without one from those of ITS that are ready
    for processing in the Americas, and from every run of the other loci."""
    ready = f"status = 'ready' and {COVERED}"
    listed = f"run in (select run from read_csv('{its_runs}', header = true, all_varchar = true))" if its_runs else ready

    def runs(folder, region, has, which):
        return f"""select sample_unit as sample, study, coalesce(biosample, run) as record, {region} as read_region, control_role is not null as control, {has} as loci
            from '{folder}/runs.parquet' join '{folder}/sample_units.parquet' using (run) left join (select run, control_role from '{folder}/run_roles.parquet') using (run)
            where {which}"""
    sources = runs(its, "read_region", "['ITS']", listed) + (f" union all by name {runs(loci, "''", 'loci', ready)}" if loci else "")
    # What is known of a sample in both catalogs is the same.
    known = f"select sample as record, {TERMS} from '{its}/sample_terms.parquet'" + (f" union all by name select sample as record, {TERMS} from '{loci}/sample_terms.parquet'" if loci else "")
    answer = con.execute(f"""with s as (select sample, study, min(record) as record, list(distinct read_region) filter (read_region <> '') as regions, bool_and(control) as named_control, flatten(list(loci)) as loci
            from ({sources}) group by sample, study), t as (select * from ({known}) qualify row_number() over (partition by record order by record) = 1)
        select s.*, t.* exclude (record) from s left join t using (record) order by sample, study""")
    names = [d[0] for d in answer.description]
    return [dict(zip(names, r)) for r in answer.fetchall()]


def shows(r):
    regions, loci = r["regions"] or [], set(r["loci"])
    full = "ITS1-5.8S-ITS2" in regions
    return [True, full or any("ITS1" in x.split(", ") for x in regions), full or any("ITS2" in x.split(", ") for x in regions), "ITS" in loci, "18S" in loci, "28S" in loci, bool(loci - {"ITS", "18S", "28S"})]


def add(row, one):
    for i, x in enumerate(one):
        row[i] += x


def places(con, old, its, loci, titles, its_runs=None):
    """places.json of the edition with loci, from that of ITS (`old`). `titles` has the title of every study."""
    centers, rows = state_centers(), samples(con, its, loci, its_runs)
    names, biomes = {n: i for i, n in enumerate(old["names"])}, {b: i for i, b in enumerate(old["biomes"])}
    was = {(s[4], s[5]): s for s in old["sites"]}
    setting, location, off = collections.Counter(), collections.Counter(), 0
    outdoors, first = [], {}
    for r in rows:
        # Few samples from the other countries name a state, so those are listed whole.
        r["home"] = r["country"] in HOME
        r["state"] = r["country"] if not r["home"] else "Ciudad de México" if r["state"] == "Distrito Federal" else r["state"]
        r["set"], r["loc"] = setting_of(r), location_of(r, centers)
        setting[r["set"]] += 1
        r["m"] = 6 if r["material_group"] == "Animal or human" else GROUP.get(r["material"], 9)
        r["shows"] = shows(r)
        if r["set"] != "outdoors":
            continue
        location[r["loc"]] += 1
        outdoors.append(r)
        if r["loc"] == "usable" and r["home"]:
            r["site"] = (round(r["lat"], 2), round(r["lon"], 2))
    kept = []
    for r in outdoors:
        if "site" not in r:
            continue
        s = was.get(r["site"])
        r["at"] = [s[6], s[2]] if s else [names.get(r["state"]), biomes.get(r["biome"], -1)]
        if r["at"][0] is None:
            off += 1 # at sea, or in no state we know
            continue
        # A sample in two studies counts once, at the first of its sites.
        r["site"] = first.setdefault((r["sample"], r["m"]), r["site"])
        kept.append(r)

    number = {s: i for i, s in enumerate(sorted({r["study"] for r in kept}))}
    groups, where = collections.defaultdict(list), {}
    for r in kept:
        groups[r["site"], r["m"]].append(r)
        where.setdefault(r["site"], r["at"])
    sites = {}
    for (site, m), list_ in sorted(groups.items()):
        by_sample, by_study, one = {}, {}, {}
        for r in list_:
            sample = by_sample.setdefault(r["sample"], [False] * len(COUNTS))
            by_sample[r["sample"]] = [a or b for a, b in zip(sample, r["shows"])]
            add(by_study.setdefault(r["study"], [0] * len(COUNTS)), r["shows"])
            one.setdefault(r["sample"], r)
        n = [sum(c) for c in zip(*by_sample.values())]
        months, years = [0] * 12, []
        for r in one.values():
            date = str(r["collected_from"] or "")
            if date[:4].isdigit() and 1950 <= int(date[:4]) <= 2030:
                years.append(int(date[:4]))
            if r["collected_precision"] in ("day", "month") and date[5:7].isdigit():
                months[int(date[5:7]) - 1] += 1
        studies = [[number[s], *(int(x) for x in c)] for s, c in sorted(by_study.items())]
        sites.setdefault(site, []).append([m, *n[:3], studies, months if any(months) else 0, *((min(years), max(years)) if years else (0, 0)), *n[3:]])

    by_state = collections.defaultdict(list)
    for r in outdoors:
        if r["state"] and (r["loc"] in ("usable", "none given", "state centre") or r["loc"] == "country centre" and not r["home"]):
            by_state[r["country"], r["state"]].append(r)
    states = []
    for (country, state), list_ in by_state.items():
        mats = [len({r["sample"] for r in list_ if r["m"] == m}) for m in range(len(MATS))]
        states.append([country, state, len({r["sample"] for r in list_}), len({r["study"] for r in list_}), mats, len({(round(r["lat"], 2), round(r["lon"], 2)) for r in list_ if r["loc"] == "usable"})])
    states.sort(key=lambda s: (-s[2], s[0], s[1]))

    def point(site, v):
        x, y = xy(site[1], site[0], 1)
        state, biome = where[site]
        return [x, y, biome, v, *site, state]
    new = {**old, "mats": MATS, "sites": [point(s, v) for s, v in sites.items()], "studies": [[s, titles.get(s) or ""] for s in number], "states": states,
           "n": {"samples": len({r["sample"] for r in rows}), "setting": dict(setting), "loc": dict(location), "off": off, "mapped": len(kept), "studies": len(number), "notstated": sum(r["m"] == 9 for r in kept)}}
    if loci:
        new["loci"] = COUNTS[3:]
    return new
