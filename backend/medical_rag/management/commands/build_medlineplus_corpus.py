from django.core.management.base import BaseCommand

from medical_rag import medlineplus


class Command(BaseCommand):
    help = ("Convert the official MedlinePlus topics file (mplus_topics_compressed_*.zip, downloaded by hand from "
            "https://medlineplus.gov/xml.html) into corpus/medlineplus.json.gz. Then run ingest_medical_docs.")

    def add_arguments(self, p):
        p.add_argument("zip_path")

    def handle(self, *a, zip_path, **o):
        data = medlineplus.parse(zip_path)
        medlineplus.write(data)
        self.stdout.write(f"{len(data['topics'])} topics, version {data['version']}, "
                          f"{medlineplus.FILE.stat().st_size / 1e6:.2f} MB")
