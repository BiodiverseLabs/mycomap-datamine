"""Put what was measured and what was predicted side by side, one row a sequence, for the website and for FungalTraits.

  python tables.py WORK OUT [--known DIR]

--known  an earlier OUT: what it marked as maybe not a fungus stays marked, because each check compares with only a sample of other organisms

After links.py, lifestyles.py and nonfungi.py for both regions. OUT gets the files that `../site/edition/ecology.py make` reads, ITS1_ecology.parquet,
ITS2_ecology.parquet and sampled.csv, and three lists of genera (README.md).
"""
import argparse
import os

import duckdb
import pandas as pd

from classes import KINDS, MATERIALS, NEEDS_WITHIN, REGIONS
from links import LEAST

MATERIAL_CLASSES = tuple(dict.fromkeys(MATERIALS.values()))
GENUS_IDENTITY = 95   # least match for a sequence to count as evidence about its genus
SPLIT = 3             # least linked sequences on each side
# How a link held up inside single studies. The first three are shown on the site, the last two are not.
TIERS = {"within": "{k}.within_yes", "across_only": "{k}.link & ~{k}.within_yes & ~{k}.within_no & ~{k}.within_mixed & ~{weak}", "mixed": "{k}.within_mixed & ~{weak}",
         "conflicting": "{k}.within_no | ({k}.link & {weak} & ~{k}.within_yes)", "raw_only": "{k}.raw & ~{k}.link"}


def quoted(name):
    return "'" + name.replace("'", "''") + "'"


def columns(kind, classes):
    """The SQL for one kind: its tiers as lists of classes, then the studies found and log2 of found over usual for each class."""
    weak = 1 << classes.index(NEEDS_WITHIN[kind]) if NEEDS_WITHIN.get(kind) in classes else 0
    yield f"{kind}.t as {kind}_studies"
    for tier, bits in TIERS.items():
        names = ", ".join(f"case when ({bits.format(k=kind, weak=weak)}) & {1 << i} > 0 then {quoted(c)} end" for i, c in enumerate(classes))
        yield f"nullif(concat_ws('; ', {names}), '') as {kind}_{tier}"
    for c in classes:
        yield f'{kind}."n_{c}" as "{kind}: {c}"'
    for c in classes:
        yield f'{kind}."x_{c}" as "{kind} log2: {c}"'


def table(con, work, out, region, known):
    folder, chosen, joins = f"{work}/{region}", [], ""
    for kind in KINDS:
        chosen += columns(kind, pd.read_csv(f"{folder}/classes_{kind}.csv")["class"].tolist())
        joins += f" left join read_parquet('{folder}/links_{kind}.parquet') {kind} on {kind}.k = s.k"
    before = f"select sequence_id128, may_not_be_a_fungus from read_parquet('{known}/{region}_ecology.parquet') where may_not_be_a_fungus is not null" if known else "select null::uuid as sequence_id128, null::varchar as may_not_be_a_fungus where false"
    con.execute(f"""copy (select s.k, s.sequence_id128, s.study_groups::bigint as study_groups, {', '.join(chosen)}, coalesce(n.other_group, b.may_not_be_a_fungus) as may_not_be_a_fungus,
          p.match_identity, p.genus, p.lifestyle, p.genus_uncertain, p.fungaltraits_primary, p.fungaltraits_secondary, p.funguild, 'this sequence' as lifestyle_from
        from read_parquet('{folder}/sequences.parquet') s left join read_parquet('{folder}/lifestyles.parquet') p using (k) left join read_parquet('{folder}/nonfungi.parquet') n using (k)
          left join ({before}) b using (sequence_id128) {joins} where s.study_groups >= {LEAST} order by s.k)
        to '{out}/{region}_ecology.parquet' (format parquet, compression zstd)""")
    shown = " or ".join(f"concat({kind}_within, {kind}_across_only, {kind}_mixed) <> ''" for kind in ("material", "habitat"))
    print(region, "sequences, linked to a material or habitat, linked without a lifestyle, maybe not fungi:", con.execute(f"""select count(*), count(*) filter (({shown}) and may_not_be_a_fungus is null),
        count(*) filter (({shown}) and may_not_be_a_fungus is null and lifestyle = ''), count(may_not_be_a_fungus) from read_parquet('{out}/{region}_ecology.parquet')""").fetchone())


def genera(con, out):
    """What the material links say about genera: those without a main lifestyle in FungalTraits, and those found both below and above ground."""
    con.execute(f"""create table g as select genus, any_value(fungaltraits_primary) as fungaltraits_primary, count(*) as sequences, max(study_groups) as max_study_groups, count(nullif(l, '')) as linked,
          {', '.join(f"count(*) filter (list_contains(string_split(l, '; '), {quoted(c)})) as {quoted(c).replace(chr(39), chr(34))}" for c in MATERIAL_CLASSES)}
        from (select *, concat_ws('; ', material_within, material_across_only, material_mixed) as l from read_parquet('{out}/ITS*_ecology.parquet'))
        where may_not_be_a_fungus is null and genus <> '' and match_identity >= {GENUS_IDENTITY} group by genus""")
    con.execute(f"copy (select * from g order by genus) to '{out}/genus_ecology.csv' (header)")
    con.execute(f"copy (select * from g where fungaltraits_primary = '' and linked > 0 order by linked desc, genus) to '{out}/fungaltraits_blank_genera_with_evidence.csv' (header)")
    con.execute(f"""copy (select * from g where greatest(soil, root) >= {SPLIT} and greatest(leaf, "flower, fruit or seed") >= {SPLIT}
        order by least(greatest(soil, root), greatest(leaf, "flower, fruit or seed")) desc, genus) to '{out}/genera_split_between_materials.csv' (header)""")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("work")
    p.add_argument("out")
    p.add_argument("--known")
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    con = duckdb.connect()
    for region in REGIONS:
        table(con, a.work, a.out, region, a.known)
    pd.concat(pd.read_csv(f"{a.work}/{region}/classes_{kind}.csv").assign(region=region, kind=kind)[["region", "kind", "class", "studies"]]
              for region in REGIONS for kind in ("material", "habitat")).to_csv(f"{a.out}/sampled.csv", index=False)
    genera(con, a.out)


if __name__ == "__main__":
    main()
