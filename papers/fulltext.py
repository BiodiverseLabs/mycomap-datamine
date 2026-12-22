"""Read open-access papers from the PMC open data bucket: sections, tables and supplementary files."""
import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile

BUCKET = "https://pmc-oa-opendata.s3.amazonaws.com/"
S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"
SHEETS = (".xlsx", ".csv", ".tsv", ".txt", ".docx", ".zip", ".xls")
BIG = 30_000_000


def files(web, pmcid):
    """(key, size) of every file kept for the newest version of a paper; empty when it is not open access."""
    body = web.get(BUCKET, {"list-type": "2", "prefix": pmcid + ".", "max-keys": "1000"}, "pmc-list")
    found = [(c.findtext(S3 + "Key"), int(c.findtext(S3 + "Size"))) for c in ET.fromstring(body).iter(S3 + "Contents")]
    if not found:
        return []
    version = lambda key: int(key.split("/")[0].split(".")[1])
    newest = max(version(k) for k, _ in found)
    return [(k, n) for k, n in found if version(k) == newest]


def squash(text):
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text or "")
    text = re.sub(r"[\u2018\u2019\u02b9\u2032]", "'", text)
    text = re.sub(r"[\u201c\u201d\u2033]", '"', text)
    return re.sub(r"\s+", " ", text).strip()


def flat(node):
    return squash("".join(node.itertext()))


def local(node):
    return node.tag.rsplit("}", 1)[-1] if isinstance(node.tag, str) else ""


def grid(table):
    """Rows of an XML table, with merged cells repeated so columns line up."""
    rows, carry = [], {}
    for tr in (n for n in table.iter() if local(n) == "tr"):
        row, col = [], 0
        cells = [n for n in tr if local(n) in ("td", "th")]
        while cells or col in carry:
            if col in carry:
                text, left = carry.pop(col)
                row.append(text)
                if left > 1:
                    carry[col] = (text, left - 1)
                col += 1
                continue
            cell = cells.pop(0)
            text = flat(cell)
            down, across = (int(re.sub(r"\D", "", cell.get(k) or "") or 1) for k in ("rowspan", "colspan"))
            for _ in range(min(across, 60)):
                row.append(text)
                if down > 1:
                    carry[col] = (text, down - 1)
                col += 1
        rows.append(row)
    return rows


def article(body):
    """dict(paragraphs=[(section, text)], tables=[(label, rows)]) from article XML."""
    root = ET.fromstring(body)
    paragraphs, tables = [], []

    def walk(node, section):
        name = local(node)
        if name in ("ref-list", "sub-article", "response"):
            return
        if name == "table-wrap":
            label = " ".join(flat(n) for n in node if local(n) in ("label", "caption"))
            for t in (n for n in node.iter() if local(n) == "table"):
                tables.append((label[:200] or "table", grid(t)))
            if label:
                paragraphs.append((section, label))
            return
        if name in ("sec", "app", "notes", "ack", "fn-group"):
            title = next((flat(n) for n in node if local(n) == "title"), "")
            section = " > ".join(x for x in (section, title or node.get("sec-type") or "") if x)
        if name in ("p", "custom-meta", "supplementary-material", "title", "article-title"):
            # tables may sit inside a paragraph
            for t in [n for n in node.iter() if local(n) == "table-wrap"]:
                walk(t, section)
            text = flat(node)
            if text:
                paragraphs.append((section, text))
            return
        for child in node:
            walk(child, section)

    front = next((n for n in root.iter() if local(n) == "article-meta"), None)
    if front is not None:
        for n in front.iter():
            if local(n) == "abstract":
                paragraphs.append(("Abstract", flat(n)))
            elif local(n) == "custom-meta":
                paragraphs.append(("Data statement", flat(n)))
    for part in ("body", "back"):
        node = next((n for n in root.iter() if local(n) == part), None)
        if node is not None:
            walk(node, "")
    return dict(paragraphs=paragraphs, tables=tables)


def sheets(name, body):
    """(label, rows) for each table in a supplementary file. Files that cannot be read give nothing."""
    low = name.lower()
    try:
        if low.endswith((".xlsx", ".xls")):
            import python_calamine
            book = python_calamine.CalamineWorkbook.from_filelike(io.BytesIO(body))
            for s in book.sheet_names[:40]:
                rows = [["" if c is None else str(c).strip() for c in r] for r in book.get_sheet_by_name(s).to_python(nrows=20000)]
                yield f"{name} [{s}]", rows
        elif low.endswith((".csv", ".tsv", ".txt")):
            text = body[:20_000_000].decode("utf-8", "replace")
            head = text[:5000]
            sep = max("\t,;", key=head.count)
            if head.count(sep) > 5:
                yield name, [r for _, r in zip(range(20000), csv.reader(io.StringIO(text), delimiter=sep))]
        elif low.endswith(".docx"):
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                if z.getinfo("word/document.xml").file_size > 50_000_000:
                    return
                root = ET.fromstring(z.read("word/document.xml"))
            for i, t in enumerate((n for n in root.iter() if local(n) == "tbl"), 1):
                yield f"{name} [table {i}]", [[flat(c) for c in r if local(c) == "tc"] for r in t if local(r) == "tr"]
        elif low.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(body)) as z:
                for f in z.infolist()[:100]:
                    if f.file_size < BIG and f.filename.lower().endswith(SHEETS) and not f.filename.lower().endswith(".zip"):
                        yield from ((f"{name}/{label}", rows) for label, rows in sheets(f.filename.split("/")[-1], z.read(f)))
    except Exception:  # a damaged or mislabelled supplement must not stop the run
        return


def docx_text(body):
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
        return [flat(p) for p in root.iter() if local(p) == "p" and flat(p)]
    except Exception:
        return []
