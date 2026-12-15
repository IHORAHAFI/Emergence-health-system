import json
import tempfile
from pathlib import Path

from django.test import TestCase

from medical_rag import books, retriever
from medical_rag.ingest import ingest
from medical_rag.models import KnowledgeDocument

BOOK = """Contents

Chapter 1 ........ 3

1 Care of the Knee

The knee is the largest joint of the body. It carries the weight of the body when a person stands, walks or climbs
stairs. Rest and a cold pack help after a small injury. Give ibuprofen 400 mg every 8 hours for the pain. Strong
muscles in the thigh protect the knee, so regular gentle exercise is useful for most people with knee problems.

References

Smith J. Some article about knees. Journal of Knees, 2020. Jones K. Another article about knees that is long enough to
be kept by mistake if the reference list were not removed from the book by the reader, which it must always be.
"""


class BookReaderTests(TestCase):
    def test_sections_without_doses_contents_or_references(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "knee.txt"
            f.write_text(BOOK, encoding="utf-8")
            b = books.build(books.read(f), "Knee book", "")
            self.assertEqual([s["title"] for s in b["sections"]], ["Care of the Knee"])
            text = b["sections"][0]["text"]
            self.assertIn("largest joint", text)
            self.assertNotIn("400 mg", text)
            books.write(b, d)
            self.assertEqual([x["title"] for x in books.load(d)], ["Care of the Knee"])

    def test_laboratory_values_are_not_doses(self):
        self.assertIn("100 mg/dL", books.clean("Fasting glucose is normally below 100 mg/dL when measured every day."))

    def test_unsupported_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.docx"
            f.write_bytes(b"x")
            with self.assertRaises(ValueError):
                books.read(f)


class StaysOnTopicTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ingest()

    def first(self, q):
        a = retriever.answer(q, use_llm=False)
        return (a["sources"] or [{"title": ""}])[0]["title"], a

    def test_book_is_loaded_and_has_no_doses(self):
        docs = KnowledgeDocument.objects.filter(origin="book")
        self.assertGreater(docs.count(), 150)
        self.assertFalse([d.slug for d in docs if books.DOSE.search(d.content)])

    def test_how_the_body_works_is_answered_from_the_book(self):
        for q, want in (("how do kidneys work", "Kidneys"), ("what does the liver do", "Liver"), ("how does the heart work", "Heart"),
                        ("how does the brain work", ("The Central Nervous System", "Brain")), ("how does digestion work", "Digestive System")):
            title, a = self.first(q)
            self.assertIn(title, (want,) if isinstance(want, str) else want, q)
            self.assertNotIn("Previous", a["answer"])

    def test_illness_questions_still_open_patient_pages(self):
        for q in ("what is malaria", "my back hurts", "what causes kidney stones", "i have a headache"):
            self.assertNotIn("book-", self.first(q)[1]["sources"][0]["doc_id"], q)

    def test_questions_that_opened_an_unrelated_page(self):
        for q, want in (("how many hours should i sleep", "Healthy Sleep"), ("my eyes are red and watery", "Pink Eye"),
                        ("how do i know if i am pregnant", "Signs of pregnancy"), ("i have lumps in my breast", "Breast Diseases"),
                        ("my heart beats very fast after coffee", "rrhythmia"), ("my neck is stiff in the morning", "Neck")):
            self.assertIn(want, self.first(q)[0], q)
        self.assertNotIn("Common Cold", self.first("why do i feel cold all the time")[0])
        for q in ("who won the election", "my phone is not charging", "why am i always hungry"):
            self.assertEqual(self.first(q)[1]["sources"], [], q)

    def test_answer_text_does_not_point_to_sources(self):
        self.assertNotIn("source page", self.first("what is hypertension")[1]["answer"].lower())


class SourcesAreNotShownTests(TestCase):
    def test_page_has_no_source_list(self):
        html = self.client.get("/assistant/").content.decode()
        self.assertNotIn("d.sources", html)
        self.assertNotIn("<b>Sources</b>", html)


class OpenTextbookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ingest()

    def test_textbooks_are_loaded_without_staff_text_or_doses(self):
        docs = KnowledgeDocument.objects.filter(origin="book", kind="textbook")
        self.assertGreater(docs.count(), 900)
        self.assertFalse([d.slug for d in docs if books.DOSE.search(d.content) or books.STAFF.search(d.content)][:5])

    def test_new_topics_from_the_textbooks(self):
        for q, want in (("what is febrile seizure", "Febrile Seizures"), ("my baby has yellow skin", "Jaundice"),
                        ("what is croup", "Croup"), ("what are beta blockers", "Beta-Blockers")):
            titles = [s["title"] for s in retriever.answer(q, use_llm=False)["sources"]]
            self.assertTrue(any(want in t for t in titles), (q, titles))

    def test_one_book_page_per_answer(self):
        kinds = [s["doc_id"].startswith("book-") for s in retriever.answer("what is tuberculosis", use_llm=False)["sources"]]
        self.assertLessEqual(sum(kinds), 1)
