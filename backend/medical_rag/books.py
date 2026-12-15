"""Reading books into the assistant's knowledge.

A book (PDF, EPUB, HTML, Markdown or plain text) is split into its sections; every section becomes one searchable
document. The result is saved as corpus/books/<slug>.json.gz, which is loaded like every other source
(ingest_medical_docs), so the server never needs the original file or a PDF library.

This is retrieval, not model training: the assistant looks the text up and quotes it, so it cannot "remember" a book
wrongly. Left out on purpose: contents pages, indexes, references, exercises, and every sentence with a medicine dose
(books for professionals contain doses; this assistant must never give one).
"""
import gzip
import hashlib
import html
import json
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path

from django.utils.text import slugify

DIR = Path(__file__).resolve().parent / "corpus" / "books"
MIN_SECTION, MAX_PART = 200, 1500
SKIP = re.compile(r"^\W*(\d[\d.]*\s*)?(table of )?(contents|index|references?|bibliography|further reading|acknowledge?ments?|copyright|"
                  r"about the authors?|contributors|glossary|abbreviations|answers?( key)?|exercises?|review( questions)?|"
                  r"quiz|foreword|preface|suggested citation|dedication|notes|list of (tables|figures))\b.{0,20}$", re.I)
DOSE = re.compile(r"\d[\d.,]*\s*(-\s*\d+\s*)?(mg|mcg|µg|micrograms?|milligrams?|iu|units?|ml|millilit(re|er)s?|g)\b(?!\s*/\s*d?l\b)"
                  r"(?=[^.]{0,60}\b(/\s*kg|per kg|kg|daily|a day|per day|once|twice|times|every|hourly|orally|oral|iv|im|dose|tablets?|stat)\b)"
                  r"|\d[\d.,]*\s*(mg|mcg|µg|micrograms?|milligrams?|iu|units?)\b(?!\s*/\s*(d?l|ml)\b)(?! of (insulin )?(the|a) )"
                  r"|\b(give|take|administer|inject)\b[^.]{0,60}\d[\d.,]*\s*(mg|mcg|µg|iu|units?|ml|g)\b(?!\s*/\s*d?l\b)", re.I)


# ------------------------------------------------------------------ reading: file -> [(heading, text)]
class _Html(HTMLParser):
    """Headings and text of a page; menus, scripts and figures are ignored."""
    SILENT = {"script", "style", "nav", "header", "footer", "svg", "figure", "table", "aside", "button"}

    def __init__(self):
        super().__init__()
        self.sections, self.head, self.silent = [["", []]], None, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SILENT:
            self.silent += 1
        elif tag in ("h1", "h2", "h3"):
            self.head = []
        elif tag == "li":
            self.sections[-1][1].append("\n- ")
        elif tag in ("p", "div", "br", "ul", "ol"):
            self.sections[-1][1].append("\n")

    def handle_endtag(self, tag):
        if tag in self.SILENT:
            self.silent = max(0, self.silent - 1)
        elif tag in ("h1", "h2", "h3") and self.head is not None:
            self.sections.append([" ".join("".join(self.head).split()), []])
            self.head = None

    def handle_data(self, data):
        if self.silent:
            return
        (self.head if self.head is not None else self.sections[-1][1]).append(re.sub(r"\s+", " ", data))


def read_html(text):
    main = re.search(r"<main\b.*?</main>", text, re.S | re.I)
    p = _Html()
    p.feed(main.group(0) if main else text)
    return [(h, "".join(t)) for h, t in p.sections]


def _heading(line):
    """Does this line of a PDF or text file look like a section title?"""
    line = line.strip()
    words = line.split()
    if not (1 <= len(words) <= 10 and 4 <= len(line) <= 80) or line[-1] in ".,;:" or not re.search(r"[A-Za-z]{3}", line):
        return False
    if re.match(r"^(chapter|section|unit|part)?\s*\d+(\.\d+)*\.?\s+[A-Z]", line, re.I):
        return True
    content = [w for w in words if len(w) > 3]
    return line.isupper() or (len(content) >= 1 and len(words) <= 8 and all(w[0].isupper() for w in content)
                              and not re.search(r"\d", line))


def read_lines(lines):
    out = [["", []]]
    for i, line in enumerate(lines):
        if line.startswith("#"):
            out.append([line.strip("# ").strip(), []])
        elif _heading(line) and (i == 0 or not lines[i - 1].strip() or re.search(r"[.!?:]\s*$", lines[i - 1])):
            out.append([re.sub(r"^(chapter|section|unit|part)?\s*\d+(\.\d+)*\.?\s+", "", line.strip(), flags=re.I), []])
        else:
            out[-1][1].append(line)
    return [(h, _paragraphs(t)) for h, t in out]


def _paragraphs(lines):
    """Joins lines that a page layout has cut, and words hyphenated at a line end."""
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            out += "\n"
        elif re.match(r"[•●▪◦\-–*]\s*\w", line):
            out += "\n- " + line.lstrip("•●▪◦-–* ")
        elif out.endswith("-") and line[0].islower():
            out = out[:-1] + line
        else:
            out += ("" if out.endswith("\n") or not out else " ") + line
    return out


def read_pdf(path):
    from pypdf import PdfReader  # needed only on the computer where the book is read
    reader = PdfReader(str(path))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("this PDF is protected with a password")
    pages = [(p.extract_text() or "").splitlines() for p in reader.pages]
    if sum(len(l) for p in pages for l in p) < 100 * max(1, len(pages)) * 0.5:
        raise ValueError("this PDF contains pictures of pages, not text (scanned book): it needs OCR first")
    # running headers, footers and page numbers: the same first / last line on many pages
    edge = {}
    for p in pages:
        for l in {re.sub(r"\d+", "#", x.strip()) for x in p[:2] + p[-2:]}:
            edge[l] = edge.get(l, 0) + 1
    lines = []
    for p in pages:
        lines += [l for i, l in enumerate(p) if not ((i < 2 or i >= len(p) - 2)
                  and (edge.get(re.sub(r"\d+", "#", l.strip()), 0) > max(3, len(pages) * 0.1) or l.strip().isdigit()))]
    return read_lines(lines)


def read_epub(path):
    out = []
    with zipfile.ZipFile(path) as z:
        for n in sorted(n for n in z.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))):
            out += read_html(z.read(n).decode("utf-8", "replace"))
    return out


def read(path):
    path = Path(path)
    kind = path.suffix.lower()
    if kind == ".pdf":
        return read_pdf(path)
    if kind == ".epub":
        return read_epub(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    if kind in (".html", ".htm"):
        return read_html(text)
    if kind in (".txt", ".md"):
        return read_lines(text.splitlines())
    raise ValueError(f"{kind or 'this'} files are not supported (use PDF, EPUB, HTML, MD or TXT)")


# ------------------------------------------------------------------ open textbooks of the NCBI Bookshelf (XML)
STAFF_SECTION = re.compile(r"nursing (diagnos|process|considerations|care plan|implications)|outcome identification|^evaluation$|^planning$|learning (activit|objectiv)|"
                           r"checklist|sample documentation|documentation|case stud|scenario|critical thinking|reflective|next generation|unfolding|"
                           r"answer key|video|implementing interventions|^medication management$|sbar|care map|concept map|administer|"
                           r"(recognize|analyze) cues|take action|evaluate outcomes|procedure|insertion|apply(ing)? |putting it all together|spotlight application|delegat|standards? of|nclex", re.I)
STAFF = re.compile(r"\bnurs(e|es|ing)\b|\bthe (client|patient)'s (chart|care plan)|\b(RN|LPN|VN|AP|UAP|CNA|NCLEX)s?\b|health care team|"
                   r"\bdocument(ed|ation|ing)?\b|per agency policy|as prescribed|\badminister|the student|this (chapter|section|book)|"
                   r"^\(?see\b|see (figure|table|the)|\bsee\s+for\b|(figure|table) \d|view the|for more information|read more|review (the|information)", re.I)
RENAME = [(re.compile(p, re.I), r) for p, r in (
    (r"^(overview|introduction|pathophysiology|description|definition)$", "What it is"), (r"^(assessment|clinical manifestations|manifestations).*", "Symptoms and examination"),
    (r"^(medical )?interventions?$", "Treatment"), (r"^(medication|pharmacolog\w*) (therapy|treatment|management).*", "Treatment with medicines"),
    (r"^surgical interventions?.*", "Treatment with surgery"), (r"^lifestyle modifications?$", "Treatment and lifestyle"),
    (r"^health teaching.*", "Living with it and prevention"), (r"^diagnostic testing.*|^laboratory (and|studies|tests).*", "Tests"))]


# titles that say nothing about a health topic, or are about running a ward
NOT_A_TOPIC = re.compile(r"^(risk factors.*|cultural factors|socioeconomic factors.*|.*\bassessments?( of.*)?|health history|physical exam.*|"
                         r"life ?span.*|interventions?|overview|physiology|anatomy|diagnostic test.*|(common )?laborator.*|common .*tests|"
                         r".* introduction|introduction.*|common .* disorders|.*social determinants.*|transportation|"
                         r"general .*|basic concepts|.*\b(leadership|conflict|feedback|prioriti[sz]\w*|time management|team|license|role|"
                         r"learners|career|legal|ethic\w*|accountab\w*|quality improvement|evidence-based|informatics|scope of|"
                         r"communicat\w*|report\w*|shift|rights of|calculat\w*|equipment|legislation|regulation|errors?|safety goals)\b.*|"
                         r".*\b(operative|nursing) care|chapter \d+.*|spotlight.*|pathophysiology|implementation.*|diagnosis \(.*|.*\((recognize|analyze|take action|evaluate).*|"
                         r"learning theor\w*|.*\b(remix|h5p|licensure|bill of rights|reposition\w*|transfer|ambulating|lowering|assisting|client handling|never events|sentinel|near misses|braden|culture of safety|early mobility|restraints|planning \(|nurse roles|in nurses|law|reasoning|clinical judgment|history and foundation|psychiatric-mental health nursing|boundaries|community health nursing)\b.*|health teaching|.*teaching.*|health literacy|standards? .*)$", re.I)
COLLECTION = re.compile(r"^(diseases,? (and|disorders)|review of|other |common |general |types of )|concepts|disorders$|diseases$|conditions$|infections$|"
                        r"medications$|drugs$|agents$", re.I)  # every part of such a section is a topic of its own


def _xml_text(node):
    """Paragraphs and lists of one section, without its sub-sections, tables, figures and reference numbers."""
    out = []

    def inline(n):
        s = n.text or ""
        for c in n:
            if c.tag not in ("xref", "sup", "fig", "graphic", "inline-graphic", "table-wrap", "label", "list", "boxed-text"):
                s += inline(c)
            s += c.tail or ""
        return re.sub(r"\[\s*(,\s*)*\]", "", s)

    for c in node:
        if c.tag == "p":
            out.append(inline(c))
            for lst in c.iter("list"):
                out += _items(lst, inline)
        elif c.tag == "list":
            out += _items(c, inline)
    return "\n".join(" ".join(x.split()) for x in out if x.strip())


def _items(lst, inline):
    return ["- " + " ".join(" ".join(inline(p) for p in item.findall("p")).split()) for item in lst.findall("list-item")]


def read_bookshelf(folder, skip=None):
    """Topics of an NCBI Bookshelf book: [(title, [(heading, text)])]. Every second-level section is one topic."""
    import xml.etree.ElementTree as ET  # the files come from the US National Library of Medicine
    topics = []
    for f in sorted(Path(folder).glob("*.nxml")):
        body = ET.parse(f).getroot().find(".//body")
        tops = []
        for sec in body.findall("sec") if body is not None else []:
            own = sec.findall("sec") if COLLECTION.search(_title(sec)) else []
            tops += own or [sec]
        for top in tops:
            title = _title(top)
            if not title or SKIP.match(title) or STAFF_SECTION.search(title) or NOT_A_TOPIC.match(title) or (skip and skip.search(title)):
                continue
            parts = []

            def walk(sec, heading):
                parts.append((heading, _xml_text(sec)))
                for s in sec.findall("sec"):
                    h = _title(s)
                    if h and not SKIP.match(h) and not STAFF_SECTION.search(h) and not STAFF.search(h) and not re.match("nursing", h, re.I):
                        walk(s, next((r for p, r in RENAME if p.match(h)), h))
            walk(top, "What it is")
            topics.append((title, parts))
    return topics


def _title(sec):
    t = sec.find("title")
    return re.sub(r"\[[\d,\s]*\]", "", " ".join("".join(t.itertext()).split())).strip(" `:") if t is not None else ""


def build_topics(topics, title, url, licence="", version=""):
    """Book data in which a topic keeps its sections (disease: what it is, causes, tests, treatment ...)."""
    out, seen = [], {}
    slug = slugify(title)[:30]
    for name, parts in topics:
        content, heads = [], {}
        for heading, text in parts:
            lines = []
            for line in clean(text).split("\n"):
                kept = " ".join(s for s in re.split(r"(?<=[.!?]) (?=[A-Z])", line) if not STAFF.search(s))
                if len(kept) > 3 and not (line.startswith("- ") and not kept.startswith("- ")):
                    lines.append(kept)
            lines = [re.sub(r"\b([Cc])lient(s?)\b", lambda m: ("P" if m[1] == "C" else "p") + "atient" + m[2], l) for l in lines]
            text = "\n".join(l for i, l in enumerate(lines)  # a list without its items, or items without a list
                             if not (l.endswith(":") and (i + 1 == len(lines) or not lines[i + 1].startswith("- "))))
            if len(text) >= 80:
                heads.setdefault(heading, []).append(text)
        for heading, texts in heads.items():
            content.append([heading, "\n".join(texts)])
        if sum(len(t) for _, t in content) < MIN_SECTION:
            continue
        name = name.title() if name.isupper() else name
        base = f"book-{slug}-{slugify(name)[:50]}"
        seen[base] = seen.get(base, 0) + 1
        out.append({"id": base if seen[base] == 1 else f"{base}-{seen[base]}", "title": name[:150], "parts": content, "url": url})
    return {"title": title, "url": url, "licence": licence, "version": version, "sections": out}


# ------------------------------------------------------------------ cleaning: sections -> documents
def clean(text):
    text = html.unescape(text).replace("\u00ad", "")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    out = []
    for line in text.split("\n"):
        line = line.strip()
        bullet = line.startswith("- ")
        kept = [s for s in re.split(r"(?<=[.!?]) (?=[A-Z])", line[2:] if bullet else line)
                if not DOSE.search(s) and not re.match(r"(figure|fig\.|table) \d", s, re.I)]
        line = " ".join(kept).strip()
        if line:
            out.append("- " + line if bullet else line)
    return "\n".join(out)


def _parts(text):
    """Long sections are cut at paragraph ends, so a search finds the right place."""
    out = [""]
    for para in text.split("\n"):
        if out[-1] and len(out[-1]) + len(para) > MAX_PART and not para.startswith("- "):
            out.append("")
        out[-1] += ("\n" if out[-1] else "") + para
    return out


def build(sections, title, url, licence="", version="", aliases=None):
    """Book data from [(heading, text)] or [(heading, text, page url)]; aliases = {heading: "everyday names"}."""
    out, seen = [], {}
    slug = slugify(title)[:50]
    for heading, text, *page in sections:
        heading = re.sub(r"^introduction to (the )?|\s*\(\d+( bones)?\)$", "", " ".join(heading.split()), flags=re.I)[:150]
        text = clean(text)
        if not heading or SKIP.match(heading) or len(text) < MIN_SECTION or sum(c.isalpha() for c in text) < 0.6 * len(text):
            continue
        base = f"book-{slug}-{slugify(heading)[:45]}"
        seen[base] = seen.get(base, 0) + 1
        out.append({"id": base if seen[base] == 1 else f"{base}-{seen[base]}", "title": heading, "text": text,
                    "aliases": (aliases or {}).get(heading, ""),
                    "url": page[0] if page else url})
    return {"title": title, "url": url, "licence": licence, "version": version, "sections": out}


def write(data, directory=DIR):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    f = directory / f"{slugify(data['title'])[:50]}.json.gz"
    f.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), 9, mtime=0))
    return f


def load(directory=DIR):
    """Knowledge documents of every saved book."""
    docs = []
    for f in sorted(Path(directory).glob("*.json.gz")):
        b = json.loads(gzip.decompress(f.read_bytes()))
        for s in b["sections"]:
            topic = "parts" in s
            parts = [(h, p) for h, t in s["parts"] for p in _parts(t)] if topic else [(s["title"], p) for p in _parts(s["text"])]
            content = "\n".join(f"## {h}\n{p}" for h, p in parts)
            docs.append({"id": s["id"], "title": s["title"], "keywords": s.get("aliases", ""), "content": content, "category": "book",
                         "kind": "textbook" if topic else "book", "source_name": b["title"], "source_url": s["url"], "emergency": False,
                         "source_version": b["version"]})
    return docs


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]
