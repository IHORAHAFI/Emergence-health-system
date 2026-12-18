"""Removes "call 912" wording from every page and JSON answer, including text stored in the database
(imported health articles, old messages). The stored data itself is not changed.
Only the phrase "call 912" is touched, so phone numbers or values that happen to contain 912 stay as they are."""
import re

_BOTH = re.compile(r"\b([Cc])all(?:ing)? 912 or use the Emergency button\b")
_CALL = re.compile(r"\b([Cc])all(ing)? 912\b")


def strip_hotline(text):
    text = _BOTH.sub(lambda m: ("U" if m.group(1) == "C" else "u") + "se the Emergency button", text)
    return _CALL.sub(lambda m: ("U" if m.group(1) == "C" else "u") + ("sing" if m.group(2) else "se") +
                     " the Emergency button", text)


class NoHotlineMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        kind = response.get("Content-Type", "")
        if (getattr(response, "streaming", False) or response.has_header("Content-Encoding")
                or not ("text/html" in kind or "application/json" in kind)):
            return response
        body = response.content.decode(response.charset or "utf-8", errors="replace")
        if "912" in body:
            new = strip_hotline(body)
            if new != body:
                response.content = new.encode(response.charset or "utf-8")
                if response.has_header("Content-Length"):
                    response["Content-Length"] = str(len(response.content))
        return response
