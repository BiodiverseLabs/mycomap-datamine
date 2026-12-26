"""Times searches on a test copy of the site. site.py QUERIES LABEL [show] [save FILE | same FILE]

The site runs as the unit trysite. Every sequence was taken from the data, so an answer without it is wrong.
"""
import hashlib, json, statistics as st, sys, threading, time, urllib.error, urllib.request as u

SITE, GROUP = "http://127.0.0.1:8099", "/sys/fs/cgroup/system.slice/trysite.service/"
queries, label, rest = json.load(open(sys.argv[1])), sys.argv[2], sys.argv[3:]
more = {"likely_errors": "show"} if "show" in rest else {}
wrong, answers = [], {}


def one(q, into):
    start = time.time()
    try:
        with u.urlopen(u.Request(SITE + "/api/v1/search", json.dumps({"sequences": q, **more}).encode(), {"content-type": "application/json"}), timeout=600) as r:
            a = json.loads(r.read())
    except (urllib.error.URLError, OSError, ValueError) as e:
        wrong.append((str(e)[:80], q[:20]))
        return
    into.append(time.time() - start)
    a.pop("edition", None)
    digest = hashlib.sha256(json.dumps(a, sort_keys=True).encode()).hexdigest()
    if answers.setdefault(q, digest) != digest:
        wrong.append(("another answer than before", q[:20]))
    if not any(m["bases"] == q for p in a["results"][0].get("pieces", []) for m in p["matches"]):
        wrong.append(("not found", q[:20]))


def memory():
    try:
        m = dict(line.split() for line in open(GROUP + "memory.stat"))
        return f"program {int(m['anon']) / 1e9:.1f} GB, files {int(m['file']) / 1e9:.1f} GB"
    except OSError:
        return ""


def together(people, line):
    line, took, start = list(line), [], time.time()

    def work():
        while line:
            try:
                q = line.pop()
            except IndexError:
                return
            one(q, took)
    threads = [threading.Thread(target=work) for _ in range(people)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    if took:
        took.sort()
        print(f"{label} | {people} at once | {len(took)} searches | median {st.median(took):.2f} s | 90% {took[int(len(took) * .9)]:.2f} | slowest {took[-1]:.2f} | {len(took) / (time.time() - start) * 60:.0f} a minute | {memory()}", flush=True)


third = len(queries) // 3
together(1, queries[:third])
together(4, queries[third:2 * third])
together(15, queries[2 * third:])
together(15, queries)  # again, with the files read
together(50, queries)
if "save" in rest:
    json.dump(answers, open(rest[rest.index("save") + 1], "w"))
if "same" in rest:
    was = json.load(open(rest[rest.index("same") + 1]))
    print(label, "| same answers as before:", sum(answers.get(q) == d for q, d in was.items()), "of", len(was))
print(label, "| wrong answers:", len(wrong), wrong[:4], flush=True)
sys.exit(1 if wrong else 0)
