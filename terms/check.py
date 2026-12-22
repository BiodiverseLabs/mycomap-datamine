"""Compare our terms with GlobalFungi's reading of the same samples, before its values fill any gap.

    python check.py out/sample_terms.parquet

GlobalFungi's staff read each paper, so it is an independent check, though not free of mistakes.
"""
import sys

import duckdb

SAME = {  # GlobalFungi's term: ours that mean the same or are more exact
    "material": {"soil": "soil,rhizosphere soil,root and soil", "topsoil": "soil,rhizosphere soil,root and soil", "root": "root,root and soil", "shoot": "leaf,stem or bark,flower,fruit,seed,plant, part unstated",
                 "rhizosphere soil": "rhizosphere soil,root and soil,soil", "deadwood": "dead wood,wood", "root + rhizosphere soil": "root and soil", "mosses": "moss or lichen", "lichen": "moss or lichen",
                 "dust": "dust or surface", "water": "water", "litter": "litter", "sediment": "sediment", "air": "air", "coral": "coral or sponge", "fungal sporocarp": "fungus"},
    "habitat": {"forest": "forest", "cropland": "farmland", "grassland": "grassland", "desert": "desert", "shrubland": "shrubland", "tundra": "tundra or alpine", "woodland": "woodland or savanna,forest",
                "wetland": "wetland", "mangrove": "wetland", "aquatic": "freshwater,marine or coastal,wetland", "anthropogenic": "urban or garden,indoor,greenhouse or laboratory,mine or industrial"},
}
con = duckdb.connect()
con.execute(f"create view t as select * from '{sys.argv[1]}'")
for ours, theirs in (("material", "globalfungi_sample_type"), ("habitat", "globalfungi_environment")):
    basis = f"case when {ours}_basis like 'GlobalFungi%' and {ours}_before_globalfungi is not null then 'study' else {ours}_basis end"
    rows = con.execute(f"select {theirs}, {ours}_before_globalfungi, {basis}, study, count(*) from t where {theirs} is not null and sample_role = 'sample' group by all").fetchall()
    tally, wrong = {}, {}
    for g, o, b, study, n in rows:
        key = b if o else "no term"
        ok = bool(o) and any(o == x for x in ("plant, part unstated",) if x in SAME[ours].get(g, "")) or bool(o) and o in SAME[ours].get(g, "").split(",")
        total = tally.setdefault(key, [0, 0, set()])
        total[0] += n
        total[1] += n * ok
        total[2].add(study)
        if o and not ok:
            w = wrong.setdefault((g, o), [0, {}])
            w[0] += n
            w[1][study] = w[1].get(study, 0) + n
    print(f"\n{ours}: samples, agree, studies")
    for k, (n, ok, s) in tally.items():
        print(f"  {k:22} {n:7,} {'' if k == 'no term' else f'{ok / n:6.1%}'} {len(s)}")
    print("  largest disagreements (GlobalFungi / ours):")
    for (g, o), (n, s) in sorted(wrong.items(), key=lambda x: -x[1][0])[:14]:
        print(f"    {g} / {o}: {n:,} in {len(s)} studies, e.g. {', '.join(sorted(s, key=s.get, reverse=True)[:4])}")
