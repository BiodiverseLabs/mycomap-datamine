"""Find where each sequence turns up more often than usual.

  python links.py WORK ITS1 material      # then habitat and host, and the same for ITS2

A sequence is linked to a class, such as leaf, when 5 or more studies found it there, at 3 or more times the usual odds, with 5% false discovery.

What is usual is worked out from sequences found by about as many studies, and inside strata, so that a sequence is only compared with others
that had the same chance. Strata: biome and primers for material, material and primers for habitat, material and biome for host, each with South America apart. Counting the
same sequences without strata gives `raw`, kept to show what the correction removed. A stratum that was sampled for one class only, such as the
soils of one lab for material, can't tell classes apart: its studies are in the counts, but not in the test.

Each link is then looked at inside single studies that sampled the class and something else: it `agrees`, is `mixed` or `opposes`, or fewer than
3 such studies exist. Last, links found in half of the studies are tested on the other half, and the result is printed.

WORK/ITS1/links_material.parquet gets a row a sequence, for those in 5 or more pairs of study and class: k, t (those pairs), raw, link, within_yes,
within_no and within_mixed (bits, in the order of classes_material.csv), and for each class n_CLASS (studies) and x_CLASS (log2 of found + 1 over usual + 1).
"""
import sys
from collections import Counter

import duckdb
import numpy as np
import pandas as pd
from scipy.stats import binom

from classes import (HOST_MATERIALS, INDOOR_AIR, KINDS, LEAST_HOST_STUDIES, MATERIALS, NO_HABITAT, NOT_FUNGAL, OUTDOOR_DUST, REGIONS, TUNDRA_SITES, WRONG_HABITAT, WRONG_TYPE, biomes, continents, hidden, lab, primers)

LEAST = 5            # studies that found it, to be compared and to be linked
LEAST_READS = 1000   # in a sample
FOLD, FALSE_DISCOVERY = 3, 0.05
CHUNK = 4_000_000
SPLITS = 50
AGREES, MIXED, OPPOSES, TOO_FEW = 1, 0, -1, 2


def classify(samples, kind):
    """Gives each sample its class and stratum, and drops the samples without one."""
    s = samples[~samples.study.isin(WRONG_TYPE + NOT_FUNGAL)]
    s = s[~((s.material == "dust or surface") & ~s.study.isin(OUTDOOR_DUST)) & ~((s.material == "air") & s.study.isin(INDOOR_AIR))].copy()
    s.loc[s.study_group.isin(TUNDRA_SITES) & s.habitat.isin(("grassland", "shrubland", "wetland")), "habitat"] = "tundra or alpine"
    material, biome, primer = s.material.map(MATERIALS), biomes(s.biome), s.primers_found.map(primers)
    primer = primer.where(s.study_group.map(lab) == s.study_group, s.study_group.map(lab))
    continent = pd.Series(continents(s.region_group), s.index) + "|"
    if kind == "material":
        s["class"], s["stratum"] = material, continent + biome + "|" + primer
    elif kind == "habitat":
        s["class"], s["stratum"] = s.habitat.where(~s.habitat.isin(NO_HABITAT) & ~s.study.isin(WRONG_HABITAT)), continent + material.fillna("x") + "|" + primer
    else:
        s["class"], s["stratum"] = s.host_family, continent + material + "|" + biome
        s = s[material.isin(HOST_MATERIALS)].copy()
        studies = s.groupby("host_family").study_group.nunique()
        known = set(studies.index[studies >= LEAST_HOST_STUDIES])
        s["class"] = s["class"].map(lambda f: f if f in known else None if pd.isna(f) else "other hosts")
    s = s[s["class"].notna() & s.stratum.notna() & s["class"].ne("")]
    # One stratum for each study and class: the one that most of its samples are in.
    size = s.groupby(["study_group", "class", "stratum"]).size().rename("size").reset_index()
    main = size.sort_values(["size", "stratum"], ascending=[False, True]).drop_duplicates(["study_group", "class"])[["study_group", "class", "stratum"]]
    return s.drop(columns="stratum").merge(main, on=["study_group", "class"])


class Counts:
    """Which units (a study and a class it sampled) found each sequence. The arrays k, unit and samples run side by side."""

    def __init__(self, con, folder, samples, kind):
        s = classify(samples, kind)
        u = s.groupby(["class", "stratum", "study_group"]).size().rename("samples").reset_index()
        u["unit"] = np.arange(len(u))
        self.units, s = u, s.merge(u.drop(columns="samples"), on=["class", "stratum", "study_group"])
        self.classes, self.strata = sorted(u["class"].unique()), sorted(u.stratum.unique())
        self.unit_class = u["class"].map({c: i for i, c in enumerate(self.classes)}).values
        self.unit_stratum = u.stratum.map({c: i for i, c in enumerate(self.strata)}).values
        # Where a stratum has one class only, finding a sequence there says nothing about the class: these units are shown but not tested.
        self.tells = u.groupby("stratum")["class"].transform("nunique").gt(1).values
        self.studies, self.unit_study = np.unique(u.study_group, return_inverse=True)
        # A site is one study in one biome, the tropics apart. A cell is the part of a unit that is at one site.
        s["biome_group"] = np.where(s.biome.fillna("").str.contains("Tropical"), "tropical ", "") + pd.Series(biomes(s.biome), s.index)
        cells = s.groupby(["unit", "biome_group", "study_group"]).size().rename("samples").reset_index()
        cells["cell"] = np.arange(len(cells))
        sites = cells[["study_group", "biome_group"]].drop_duplicates().reset_index(drop=True)
        self.site_study = np.searchsorted(self.studies, sites.study_group)
        self.cell_site = cells.merge(sites.reset_index(names="site"), on=["study_group", "biome_group"]).sort_values("cell")["site"].values
        self.cell_class = self.unit_class[cells.unit.values]
        self.sampled = np.zeros((len(sites), len(self.classes)))
        np.add.at(self.sampled, (self.cell_site, self.cell_class), cells.samples.values)
        s = s.merge(cells.drop(columns="samples"), on=["unit", "biome_group", "study_group"])
        con.register("sample_cell", s[["sid", "cell"]].astype(np.int32))
        d = con.execute(f"select k, cell, count(*)::int as samples from read_parquet('{folder}/found.parquet') join sample_cell using (sid) group by all order by k, cell").fetchnumpy()
        self.cell_k, self.cell, self.samples = np.asarray(d["k"], np.int32), np.asarray(d["cell"], np.int32), np.asarray(d["samples"])
        unit = cells.unit.values[self.cell]
        first = np.ones(len(unit), bool)
        first[1:] = (self.cell_k[1:] != self.cell_k[:-1]) | (unit[1:] != unit[:-1])
        self.k, self.unit = self.cell_k[first], unit[first].astype(np.int32)


class Fit:
    """Found and usual numbers of studies by class, for the sequences in at least `least` units of those given."""

    def __init__(self, c, least=LEAST, some=slice(None)):
        k, unit = c.k[some], c.unit[some]
        total = np.bincount(k)
        self.k = np.where(total >= least)[0]
        self.row = np.full(len(total), -1, np.int32)
        self.row[self.k] = np.arange(len(self.k))
        use = self.row[k] >= 0
        row, unit = self.row[k[use]].astype(np.int64), unit[use]
        self.total = total[self.k]
        units, classes, strata, n = len(c.units), len(c.classes), len(c.strata), len(self.k)
        # Sequences found by about as many studies are compared with each other.
        group = np.unique(np.floor(np.log(self.total) * 3).astype(int), return_inverse=True)[1]
        groups = group.max(initial=-1) + 1
        finds = np.bincount(group[row] * units + unit, minlength=groups * units).reshape(groups, units).astype(float)
        share = np.zeros((groups, classes))
        np.add.at(share.T, c.unit_class, finds.T)
        self.usual_raw = (share / share.sum(1, keepdims=True))[group] * self.total[:, None]
        share = np.zeros((groups, strata, classes))
        np.add.at(share, (slice(None), c.unit_stratum, c.unit_class), finds)
        share = (share + 1e-9) / (share + 1e-9).sum(2, keepdims=True)
        self.usual = np.zeros((n, classes))
        for i in range(0, len(row), CHUNK):
            r = row[i:i + CHUNK]
            each = share[group[r], c.unit_stratum[unit[i:i + CHUNK]]]
            for x in range(classes):
                self.usual[:, x] += np.bincount(r, each[:, x], n)
        self.found = np.bincount(row * classes + c.unit_class[unit], minlength=n * classes).reshape(-1, classes)

    def links(self, usual):
        """Which sequences and classes are linked, as a table of true and false."""
        i, j = np.where(self.found >= LEAST)
        found, total = self.found[i, j], self.total[i]
        chance = np.clip(usual[i, j] / total, 1e-6, 1 - 1e-6)
        p = binom.sf(found - 1, total, chance)
        # Benjamini and Hochberg, over every pair of sequence and class, the untested ones too.
        order = np.argsort(p)
        q = np.empty(len(p))
        q[order] = np.minimum.accumulate((p[order] * self.found.size / np.arange(1, len(p) + 1))[::-1])[::-1]
        odds = ((found + .5) / (total - found + .5)) / (chance / (1 - chance))
        linked = np.zeros(self.found.shape, bool)
        good = (q < FALSE_DISCOVERY) & (odds >= FOLD)
        linked[i[good], j[good]] = True
        return linked


def within(c, fit, wanted, studies=None):
    """Looks inside single studies that sampled a class and others: is the sequence in a larger share of that class's samples?
    Samples are compared only inside one biome: a study of forests in Panama and grasslands in Minnesota says nothing about forest.
    wanted: which rows of fit to look at. studies: only in these."""
    row = np.full(max(c.cell_k.max(), fit.k.max(initial=0)) + 1, -1)
    row[fit.k] = np.arange(len(fit.k))
    use = row[c.cell_k] >= 0
    use[use] = wanted[row[c.cell_k[use]]]
    if studies is not None:
        use &= studies[c.site_study[c.cell_site[c.cell]]]
    said = np.full(fit.found.shape, TOO_FEW, np.int8)
    f = pd.DataFrame({"row": row[c.cell_k[use]], "site": c.cell_site[c.cell[use]], "class": c.cell_class[c.cell[use]], "n": c.samples[use]})
    f = f.groupby(["row", "site", "class"]).n.sum().reset_index()
    all_ = f.groupby(["row", "site"]).n.sum().rename("all").reset_index()
    everywhere = c.sampled.sum(1)
    for x in range(len(c.classes)):
        sampled, others = c.sampled[:, x], everywhere - c.sampled[:, x]
        both = (sampled > 0) & (others > 0)
        enough = [np.bincount(c.site_study, np.where(both, n, 0), len(c.studies)) >= 2 for n in (sampled, others)]
        both &= (enough[0] & enough[1])[c.site_study]
        d = all_[both[all_.site.values]].merge(f[f["class"] == x][["row", "site", "n"]], on=["row", "site"], how="left").fillna({"n": 0})
        a, b, here, there = d.n.values, (d["all"] - d.n).values, sampled[d.site.values], others[d.site.values]
        # One vote for each study: the difference in share, added up over its biomes (Mantel and Haenszel's weights).
        votes = pd.DataFrame({"row": d.row.values, "study": c.site_study[d.site.values], "more": (a * there - b * here) / (here + there)})
        votes = votes.groupby(["row", "study"]).more.sum().reset_index()
        up, n = np.bincount(votes.row, votes.more > 1e-9, len(fit.k)), np.bincount(votes.row, minlength=len(fit.k))
        share = up / np.maximum(n, 1)
        agrees = (binom.sf(up - 1, np.maximum(n, 1), .5) < .13) & (share >= .75)
        said[:, x] = np.where(n < 3, TOO_FEW, np.where(agrees, AGREES, np.where(share <= .34, OPPOSES, MIXED)))
    return said


def tally(said):
    return {name: int((said == value).sum()) for name, value in (("agrees", AGREES), ("mixed", MIXED), ("opposes", OPPOSES), ("too few studies", TOO_FEW))}


def total(tallies):
    return dict(sum((Counter(t) for t in tallies), Counter()))


def unseen(c, seed, hide=()):
    """Links found in one half of the studies, tested inside single studies of the other half. For comparison, the same with the classes dealt out anew.
    Last, by class, only the links that the site would show from the first half alone: none that went the opposite way there, and none to the classes in `hide`."""
    rng = np.random.default_rng(seed)
    labs, of = np.unique([lab(g) for g in c.studies], return_inverse=True)
    first = np.zeros(len(labs), bool)
    first[rng.permutation(len(first))[:len(first) // 2]] = True
    first = first[of]
    half = Fit(c, some=(first[c.unit_study] & c.tells)[c.unit])
    linked = half.links(half.usual)
    said = within(c, half, linked.any(1), ~first)
    i, j = np.where(linked)
    dealt = rng.permutation(j)
    other = dealt != j
    by_class = {name: tally(said[i[j == x], x]) for x, name in enumerate(c.classes) if (said[i[j == x], x] != TOO_FEW).sum() > 9}
    there = within(c, half, linked.any(1), first)
    shown = linked & (there != OPPOSES) & ~np.isin(c.classes, hide)
    return tally(said[i, j]), tally(said[i[other], dealt[other]]), by_class, {name: tally(said[shown[:, x], x]) for x, name in enumerate(c.classes)}


def main(work, region, kind):
    con, folder = duckdb.connect(), f"{work}/{region}"
    samples = con.execute(f"select s.* from read_parquet('{work}/samples.parquet') s join read_parquet('{folder}/depth.parquet') d using (sid) where d.reads >= {LEAST_READS} order by sid").df()
    c = Counts(con, folder, samples, kind)
    fit, test = Fit(c), Fit(c, some=c.tells[c.unit])
    raw, link = np.zeros(fit.found.shape, bool), np.zeros(fit.found.shape, bool)
    raw[fit.row[test.k]], link[fit.row[test.k]] = test.links(test.usual_raw), test.links(test.usual)
    said = within(c, fit, (raw | link).any(1))
    print(region, kind, "sequences", len(fit.k), "linked", int(link.any(1).sum()), "before correction", int(raw.any(1).sum()))
    studies = c.units.groupby("class").study_group.nunique()
    print("  studies and links by class", {name: (int(studies[name]), int(link[:, x].sum())) for x, name in enumerate(c.classes)})
    print("  inside single studies", tally(said[link]), "links the correction removed", tally(said[raw & ~link]), flush=True)
    bit = 1 << np.arange(len(c.classes))
    out = {"k": fit.k, "t": fit.total.astype(np.int16), "raw": raw.dot(bit), "link": link.dot(bit),
           "within_yes": (link & (said == AGREES)).dot(bit), "within_no": (link & (said == OPPOSES)).dot(bit), "within_mixed": (link & (said == MIXED)).dot(bit)}
    for x, name in enumerate(c.classes):
        out[f"n_{name}"] = fit.found[:, x].astype(np.int16)
        out[f"x_{name}"] = np.round(np.log2((fit.found[:, x] + 1) / (fit.usual[:, x] + 1)), 2).astype(np.float32)
    con.register("table_", pd.DataFrame(out))
    con.execute(f"copy table_ to '{folder}/links_{kind}.parquet' (format parquet, compression zstd)")
    pd.DataFrame({"class": c.classes, "studies": [int(studies[name]) for name in c.classes]}).to_csv(f"{folder}/classes_{kind}.csv", index=False)
    # Which studies fall in which half matters a lot, so add up many ways to split them: with ten, some figures moved by 10 points or more from one run to the next.
    tests = [unseen(c, seed, hidden(kind, region)) for seed in range(SPLITS)]
    print("  tested on unseen studies", total(t[0] for t in tests), "classes dealt out anew", total(t[1] for t in tests))
    print("  by class", {name: total(t[2].get(name, {}) for t in tests) for name in c.classes if any(name in t[2] for t in tests)})
    print("  by class, only links like those shown", {name: total(t[3][name] for t in tests) for name in c.classes}, flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[2] not in REGIONS or sys.argv[3] not in KINDS:
        sys.exit(__doc__)
    main(*sys.argv[1:])
