from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from medical_rag import books

FOLDER = Path(settings.BASE_DIR) / "books_to_read"


class Command(BaseCommand):
    help = ("Read medical books (PDF, EPUB, HTML, MD, TXT) into the assistant. Without a file it reads everything in "
            "backend/books_to_read/. Only use books you are allowed to reuse. Then run ingest_medical_docs.")

    def add_arguments(self, p):
        p.add_argument("file", nargs="?")
        p.add_argument("--title", help="Title of the book (default: the file name)")
        p.add_argument("--url", default="", help="Where the book is published")
        p.add_argument("--licence", default="", help='For example "CC BY 4.0" or "public domain"')
        p.add_argument("--show", action="store_true", help="Only list the sections found; save nothing")

    def handle(self, *a, file=None, title=None, url="", licence="", show=False, **o):
        FOLDER.mkdir(exist_ok=True)
        files = [Path(file)] if file else sorted(f for f in FOLDER.iterdir() if f.suffix.lower() in
                                                 (".pdf", ".epub", ".html", ".htm", ".md", ".txt"))
        if not files:
            raise CommandError(f"No books found. Put your files in {FOLDER}")
        if title and len(files) > 1:
            raise CommandError("--title can only be used with one file")
        for f in files:
            try:
                data = books.build(books.read(f), title or f.stem.replace("_", " ").strip(), url, licence,
                                   books.fingerprint(f))
            except (ValueError, OSError) as e:
                self.stderr.write(self.style.ERROR(f"{f.name}: {e}"))
                continue
            n = len(data["sections"])
            if show:
                for s in data["sections"]:
                    self.stdout.write(f"  {s['title']}  ({len(s['text'])} characters)")
            if not n:
                self.stderr.write(self.style.ERROR(f"{f.name}: no readable sections found"))
                continue
            where = "not saved" if show else f"saved as {books.write(data).name}"
            self.stdout.write(self.style.SUCCESS(f"{f.name}: {n} sections, {where}"))
        if not show:
            self.stdout.write("Now run: manage.py ingest_medical_docs")
