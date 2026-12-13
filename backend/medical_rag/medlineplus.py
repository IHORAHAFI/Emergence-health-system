"""MedlinePlus health topics (US National Library of Medicine) as knowledge documents.

The English health-topic summaries are works of the US government and in the public domain; MedlinePlus asks to be
named as the source (https://medlineplus.gov/about/using/usingcontent/). Only those summaries are used - never the
licensed encyclopedia, drug or image content. build_medlineplus_corpus turns the official XML file into
corpus/medlineplus.json.gz, which ingest.py loads like every other document (pending clinical review).

The wording is kept, with one safety change: US telephone numbers do not work in Rwanda, so local_numbers() replaces
911 by the Rwandan ambulance number 912 and removes US-only helplines.
"""
import gzip
import hashlib
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path

FILE = Path(__file__).resolve().parent / "corpus" / "medlineplus.json.gz"


# "Cutting" is an alias of Self-Harm: "I have a small cut" must not open that page
UNSAFE_ALIASES = {"Cutting"}


class _Text(HTMLParser):
    """HTML summary -> '## heading' sections, '- ' bullet lines and plain paragraphs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.buf, self.prefix = [], [], ""

    def flush(self):
        t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if t:
            self.out.append(self.prefix + t)
        self.buf, self.prefix = [], ""

    def handle_starttag(self, tag, attrs):
        if tag in ("p", "li", "ul", "ol", "br", "div") or re.fullmatch(r"h\d", tag):
            self.flush()
            self.prefix = "- " if tag == "li" else "## " if re.fullmatch(r"h\d", tag) else ""

    def handle_endtag(self, tag):
        if tag in ("p", "li", "ul", "ol", "div") or re.fullmatch(r"h\d", tag):
            self.flush()

    def handle_data(self, data):
        self.buf.append(data)


_CREDIT = re.compile(r"^(NIH:|Centers for Disease|Dept\. of|Department of|Food and Drug|Environmental Protection|"
                     r"Federal |National |Substance Abuse|Agency for|Administration for|Occupational )[^.]{0,120}$")


def to_text(summary):
    p = _Text()
    p.feed(summary)
    p.close()
    p.flush()
    lines = p.out
    while lines and _CREDIT.match(lines[-1]):
        lines = lines[:-1]
    return "\n".join(lines)


def local_numbers(text):
    """US emergency numbers -> Rwanda. A patient must never be told to dial a number that does not work here."""
    out, told = [], False
    for line in text.split("\n"):
        line = re.sub(r"\s*(at|by calling|on)?\s*\(?1-8\d\d-[\dA-Z-]+\)?", "", line)
        line = re.sub(r"(?<![\d-])(9-1-1|911)(?![\d-])", "912", line)
        if re.search(r"(?<!\d)(988|711)(?!\d)", line):
            line, told = ("" if told else "In immediate danger, call 912 or use the Emergency button now."), True
        if line.strip():
            out.append(line)
    return "\n".join(out)


def parse(zip_path):
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(zip_path) as z:
        name = next(n for n in z.namelist() if n.endswith(".xml"))
        root = ET.fromstring(z.read(name))
    version = re.search(r"\d{4}-\d{2}-\d{2}", name).group(0)
    topics = []
    for t in root.findall("health-topic"):
        if t.get("language") != "English":
            continue
        text = local_numbers(to_text(t.findtext("full-summary") or ""))
        if len(text) < 80:
            continue
        groups = [g.text for g in t.findall("group")]
        topics.append({"id": "mplus-" + Path(t.get("url")).stem[:100].lower(), "title": t.get("title"), "url": t.get("url"),
                       "aliases": [a.text for tag in ("also-called", "see-reference") for a in t.findall(tag) if a.text],
                       "groups": groups, "text": text})
    return {"source": "MedlinePlus health topics, US National Library of Medicine",
            "file": name, "sha256": hashlib.sha256(Path(zip_path).read_bytes()).hexdigest(),
            "version": version, "topics": topics}


def write(data):
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    FILE.write_bytes(gzip.compress(raw, 9, mtime=0))


def load():
    """Knowledge documents in the same shape as corpus files ([] when the file is absent)."""
    if not FILE.exists():
        return []
    data = json.loads(gzip.decompress(FILE.read_bytes()))
    return [{"id": t["id"], "title": t["title"], "keywords": ", ".join(a for a in t["aliases"] if a not in UNSAFE_ALIASES), "content": t["text"],
             "category": (t["groups"] or [""])[0], "kind": "symptom" if "Symptoms" in t["groups"] else "topic",
             "source_name": "MedlinePlus, US National Library of Medicine", "source_url": t["url"],
             "source_version": data["version"], "emergency": False} for t in data["topics"]]
