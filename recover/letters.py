"""Draft one message per author for the studies whose place nothing else can tell, with a table for them to fill in.

    python letters.py --recovery out/recovery.parquet --gaps out/gaps.parquet --runs runs.parquet --private private [--first 20]

It only writes files, into --private. It never sends anything. asked.csv keeps who was asked about what, and the answer;
people already in it are left out, so nobody is written to twice about the same study.
"""
import argparse
import re
from pathlib import Path

import pandas as pd

ASKED = ["study", "email", "name", "drafted", "sent", "reminded", "answered", "outcome"]  # outcome: answered, declined, bounced, no reply
WHAT = {"place": "where the samples were taken", "coordinates": "the coordinates", "date": "when they were taken", "habitat": "the habitat"}
UPDATE = {"S": "by writing to biosamplehelp@ncbi.nlm.nih.gov", "E": "through your Webin account at ENA", "D": "by asking the DDBJ BioSample team"}
SHARED = re.compile(r"^(info|admin|support|office|contact|data|submission|sra|genomics|sequencing|bioinformatics|service)\b", re.I)


def choose(studies, submitters, authors):
    """{study: (name, email)}: the paper's corresponding author first, then the submitter; a shared mailbox only when there is nobody else."""
    out = {}
    for s in studies:
        found = [tuple(x) for t in (authors, submitters) for x in t[t.study == s][["name", "email"]].itertuples(index=False)]
        found = [(n if isinstance(n, str) else None, e) for n, e in found]
        if found:
            out[s] = min(found, key=lambda x: bool(SHARED.match(x[1])))
    return out


def message(name, studies):
    """The text for one person. studies: rows with study, title, doi, samples, asks (list), from_people."""
    many = len(studies) > 1
    lines = [f"Subject: Where were your fungal ITS samples taken? ({', '.join(studies.study[:3])}{' and more' if len(studies) > 3 else ''})", "",
             f"Dear {name or 'colleague'},", "",
             f"I am writing about {'some sequence data' if many else 'sequence data'} you deposited in the public archive. "
             "MycoMap DataMine is a free, open catalog of public fungal ITS data. "
             f"The archive record of {'these studies' if many else 'this study'} does not say where the samples were taken, so nobody can use them to learn where these fungi live:", ""]
    for s in studies.itertuples():
        lines.append(f"- {s.study}: {s.title or 'no title'} ({s.samples:,} sample{'s' if s.samples != 1 else ''}). Missing: {', '.join(WHAT[x] for x in s.asks)}.")
    lines += ["", "Could you tell us? A reply in a sentence is enough, for example \"all from one field near Kunming, China, June 2019\". "
              "If the samples come from several places, the attached table lists them, ready to fill in."]
    if studies.from_people.any():
        lines += ["", "For samples from people, the country or city is all we ask. Please send nothing that could identify anyone."]
    copies = studies.original_record.notna()
    if copies.any():
        lines += ["", f"{'This record is' if copies.all() and not many else 'Some of these records are'} a copy of one in China's National Genomics Data Center, and the place was not copied with it. "
                  "If you gave it there, just send us what that record says."]
    kinds = sorted({UPDATE[s[0]] for s in studies.study[~copies]})
    lines += ["", (f"The best place for this information is the archive itself, where everyone will find it. You can add it there {' or '.join(kinds)}. "
                   "If you would rather not, we can show" if kinds else "We can show") + " your answer beside the study, credited to you, under CC BY 4.0. Please say if you do not want that, or if the place was left out on purpose.",
              "", "Thank you,", "[name]", "MycoMap DataMine"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    for name in ("--recovery", "--gaps", "--runs", "--private"):
        ap.add_argument(name, required=True)
    ap.add_argument("--links", help="judged.parquet, to write to the authors of papers")
    ap.add_argument("--first", type=int, default=20, help="how many people, those with the most samples first")
    ap.add_argument("--date", required=True)
    a = ap.parse_args()
    private = Path(a.private)
    d = pd.read_parquet(a.recovery)
    d = d[(d.next_step == "write to the author") & d.can_ask]
    asked = pd.read_csv(private / "asked.csv") if (private / "asked.csv").exists() else pd.DataFrame(columns=ASKED)
    d = d[~d.study.isin(asked.study)].merge(pd.read_parquet(a.gaps)[["study", "lack_coordinates", "lack_date", "lack_habitat", "from_people"]], on="study")
    submitters = pd.read_csv(private / "submitters.csv")
    authors = pd.DataFrame(columns=["study", "name", "email"])
    if a.links and (private / "authors.csv").exists():
        j = pd.read_parquet(a.links)
        authors = j[j.relation == "made the data"][["study", "paper_id"]].merge(pd.read_csv(private / "authors.csv"), on="paper_id")
    who = choose(d.study, submitters, authors)
    d = d[d.study.isin(who)]
    d["asks"] = [["place"] + [f for f in ("coordinates", "date", "habitat") if r[f"lack_{f}"] > 0 and not r.from_people] for _, r in d.iterrows()]
    d["name"], d["email"] = [who[s][0] for s in d.study], [who[s][1] for s in d.study]
    order = d.groupby("email").samples_without_place.sum().sort_values(ascending=False)
    runs = pd.read_parquet(a.runs, columns=["study", "biosample", "sample_name", "library_name", "isolation_source", "host", "collection_date"])
    folder = private / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    new = []
    for i, email in enumerate(order.index[: a.first], 1):
        g = d[d.email == email]
        stem = f"{i:03d}-{g.study.iloc[0]}"
        (folder / f"{stem}.txt").write_text(f"To: {email}\n" + message(g["name"].iloc[0], g))
        t = runs[runs.study.isin(g.study)].drop_duplicates(["study", "biosample"]).rename(columns={"collection_date": "date"})
        t.assign(place="", latitude="", longitude="", notes="").to_csv(folder / f"{stem}-samples.csv", index=False)
        new += [dict(study=s, email=email, name=g["name"].iloc[0], drafted=a.date) for s in g.study]
    pd.concat([asked, pd.DataFrame(new, columns=ASKED)], ignore_index=True).to_csv(private / "asked.csv", index=False)
    print(len(order), "people could be asked about", len(d), "studies,", int(d.samples_without_place.sum()), "samples; drafted", min(a.first, len(order)),
          "covering", int(order.head(a.first).sum()))
    for n in (20, 50, 100, 200, 400):
        print("  the first", n, "people cover", int(order.head(n).sum()))


if __name__ == "__main__":
    main()
