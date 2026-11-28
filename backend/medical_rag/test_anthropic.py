"""Anthropic integration (all mocked - no real API call, no key needed): missing / invalid key, timeout, API errors,
successful grounded answer, citation verification against the retrieved passages, usage records, secrecy."""
import io
import os
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2
from django.core.management import CommandError, call_command
from django.test import TestCase

from . import llm, retriever
from .models import LLMCall

FAKE_KEY = "sk-ant-test-DO-NOT-LEAK-1234567890"
_REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(cls, code, message="error"):
    return cls(message, response=httpx2.Response(code, request=_REQ), body=None)


def text_block(text, *cites):
    return SimpleNamespace(type="text", text=text, citations=list(cites) or None)


def cite(index, quote):
    return SimpleNamespace(document_index=index, cited_text=quote)


def response(*blocks, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, stop_details=None, content=list(blocks), _request_id="req_test123",
                           usage=SimpleNamespace(input_tokens=1200, output_tokens=150, cache_read_input_tokens=0))


class Base(TestCase):
    def ask(self, effect, question="What is malaria?"):
        client = mock.Mock()
        if isinstance(effect, Exception):
            client.beta.messages.create.side_effect = effect
        else:
            client.beta.messages.create.side_effect = effect if callable(effect) else (lambda **kw: effect)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": FAKE_KEY}), \
                mock.patch.object(llm, "_get_client", return_value=client):
            return retriever.answer(question), client


class MissingKeyTests(Base):
    def test_falls_back_to_knowledge_base_without_calling_api(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
            with mock.patch.object(llm, "_get_client") as get:
                a = retriever.answer("What is malaria?")
        self.assertEqual(a["mode"], "extractive")
        self.assertTrue(a["sources"])
        get.assert_not_called()
        self.assertFalse(LLMCall.objects.exists())

    def test_check_command_explains_setup(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)
            with self.assertRaises(CommandError):
                call_command("check_anthropic", stdout=out)
        self.assertIn("NOT configured", out.getvalue())
        self.assertIn("ANTHROPIC_API_KEY=", out.getvalue())


class ErrorTests(Base):
    def check(self, exc, outcome, status=None):
        with self.assertLogs("medical_rag.llm", level="WARNING") as logs:
            a, _ = self.ask(exc)
        self.assertEqual(a["mode"], "extractive")  # the user still gets the trusted answer
        self.assertTrue(a["ok"])
        call = LLMCall.objects.get()
        self.assertEqual(call.outcome, outcome)
        self.assertEqual(call.status_code, status)
        self.assertNotIn(FAKE_KEY, "\n".join(logs.output))

    def test_invalid_key(self):
        self.check(status_error(anthropic.AuthenticationError, 401, "invalid x-api-key"), "auth_error", 401)

    def test_permission_denied(self):
        self.check(status_error(anthropic.PermissionDeniedError, 403), "auth_error", 403)

    def test_timeout(self):
        self.check(anthropic.APITimeoutError(request=_REQ), "timeout")

    def test_network_error(self):
        self.check(anthropic.APIConnectionError(request=_REQ), "connection_error")

    def test_rate_limit(self):
        self.check(status_error(anthropic.RateLimitError, 429), "rate_limited", 429)

    def test_server_error(self):
        self.check(status_error(anthropic.InternalServerError, 500), "api_error", 500)

    def test_bad_request(self):
        self.check(status_error(anthropic.BadRequestError, 400), "bad_request", 400)

    def test_unexpected_sdk_error(self):
        self.check(anthropic.AnthropicError("unparseable response"), "api_error")

    def test_refusal(self):
        a, _ = self.ask(response(stop="refusal"))
        self.assertEqual(a["mode"], "extractive")
        self.assertEqual(LLMCall.objects.get().outcome, "refusal")

    def test_emergency_banner_survives_api_failure(self):
        a, _ = self.ask(anthropic.APITimeoutError(request=_REQ), question="my father has crushing chest pain")
        self.assertTrue(a["emergency"])


class SuccessAndCitationTests(Base):
    def test_successful_grounded_answer(self):
        def respond(**kw):
            docs = [b for b in kw["messages"][-1]["content"] if b["type"] == "document"]
            return response(text_block("Malaria is an infection spread by mosquito bites.",
                                       cite(0, docs[0]["source"]["data"][:80])),
                            text_block("\n\nHow long have you had symptoms?"))
        a, client = self.ask(respond)
        self.assertEqual(a["mode"], "llm_grounded")
        self.assertIn("[1]", a["answer"])
        self.assertIn("How long have you had symptoms?", a["answer"])  # uncited follow-up question kept
        self.assertEqual([s["n"] for s in a["sources"]], [1])
        kw = client.beta.messages.create.call_args.kwargs
        docs = [b for b in kw["messages"][-1]["content"] if b["type"] == "document"]
        self.assertTrue(docs and all(d["citations"] == {"enabled": True} for d in docs))
        self.assertEqual(kw["fallbacks"], "default")
        call = LLMCall.objects.get()
        self.assertEqual((call.outcome, call.input_tokens, call.output_tokens, call.citations_verified),
                         ("ok", 1200, 150, 1))
        self.assertEqual(call.request_id, "req_test123")

    def test_fabricated_quote_is_removed(self):
        def respond(**kw):
            real = kw["messages"][-1]["content"][0]["source"]["data"][:80]
            return response(text_block("Malaria is caused by a parasite.", cite(0, real)),
                            text_block(" Drinking salt water cures it.", cite(0, "drinking salt water cures malaria")))
        a, _ = self.ask(respond)
        self.assertEqual(a["mode"], "llm_grounded")
        self.assertNotIn("salt water", a["answer"])
        self.assertEqual(LLMCall.objects.get().citations_rejected, 1)

    def test_wrong_document_index_rejected(self):
        def respond(**kw):
            real = kw["messages"][-1]["content"][0]["source"]["data"][:80]
            return response(text_block("Claim.", cite(0, real)), text_block(" Other claim.", cite(42, real)))
        a, _ = self.ask(respond)
        self.assertNotIn("Other claim", a["answer"])

    def test_no_verified_citation_falls_back(self):
        a, _ = self.ask(response(text_block("Malaria is caused by bad air [1].")))  # cites nothing real
        self.assertEqual(a["mode"], "extractive")
        self.assertEqual(LLMCall.objects.get().outcome, "unsupported")

    def test_model_numbers_never_trusted(self):
        text, cited, verified, rejected = llm.verify_citations(
            [text_block("Fact [3].", cite(0, "an infection spread by mosquitoes"))],
            [{"text": "Malaria is an infection spread by mosquitoes."}])
        self.assertEqual((text, cited, verified, rejected), ("Fact.[1]", [1], 1, 0))  # model's [3] replaced

    def test_too_short_quote_rejected(self):
        _t, cited, verified, rejected = llm.verify_citations(
            [text_block("Fever.", cite(0, "fever"))], [{"text": "Fever is common in malaria."}])
        self.assertEqual((cited, verified, rejected), ([], 0, 1))

    def test_whitespace_and_case_tolerant(self):
        _t, cited, _v, _r = llm.verify_citations(
            [text_block("x", cite(0, "Spread  by\nMOSQUITO bites"))], [{"text": "It is spread by mosquito bites."}])
        self.assertEqual(cited, [1])


class CheckCommandTests(TestCase):
    def run_cmd(self, effect):
        client = mock.Mock()
        client.beta.messages.create.side_effect = effect
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": FAKE_KEY}), \
                mock.patch.object(llm, "_get_client", return_value=client), redirect_stdout(out):
            try:
                call_command("check_anthropic", stdout=out)
                ok = True
            except CommandError:
                ok = False
        self.assertNotIn(FAKE_KEY, out.getvalue())
        return ok, out.getvalue()

    def test_success(self):
        ok, out = self.run_cmd(lambda **kw: response(text_block("CONNECTED")))
        self.assertTrue(ok)
        self.assertIn("CONNECTED in", out)
        self.assertIn("configured (hidden)", out)
        self.assertEqual(LLMCall.objects.get().purpose, "check")

    def test_invalid_key(self):
        ok, out = self.run_cmd(status_error(anthropic.AuthenticationError, 401))
        self.assertFalse(ok)
        self.assertIn("key was rejected", out)

    def test_timeout(self):
        ok, out = self.run_cmd(anthropic.APITimeoutError(request=_REQ))
        self.assertFalse(ok)
        self.assertIn("timeout", out)
