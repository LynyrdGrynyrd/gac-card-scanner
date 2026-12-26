"""JSON in and out of the web server, without the characters app/textclean.py describes (2026-12)."""

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from .textclean import clean, mend, tidy


class SafeJSON(JSONResponse):
    """The default answer of the app: one bad character in one row must never hide all the others (history written by an
    older version can still hold one)."""

    def render(self, content):
        try:
            return super().render(content)
        except UnicodeEncodeError:
            return super().render(clean(content, mend))


def _route(text):
    class CleanRequest(Request):
        async def json(self):
            return clean(await super().json(), text)

    class CleanRoute(APIRoute):  # FastAPI's documented way to change how a request body is read
        def get_route_handler(self):
            handler = super().get_route_handler()

            async def run(request):
                return await handler(CleanRequest(request.scope, request.receive))

            return run

    return CleanRoute


CleanText = _route(tidy)
MendedText = _route(mend)  # for sign-in: a password is never changed, except that it has to be valid text
