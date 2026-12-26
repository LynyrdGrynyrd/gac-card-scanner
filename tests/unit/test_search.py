"""Finding a card in the review queue: the search the server does for "All batches" (GET /api/cards?q=…), the text it sends for the
search inside one batch, the filter "Not in an MC Trade file yet", what Undo says, and what the server log keeps of a search."""

import logging


def test_the_server_log_has_no_search_text(env):
    """uvicorn writes the whole address of every request; a search is a person's name. That the running server uses this is
    checked in tests/e2e/test_search.py: starting and stopping the app in here would stop reading for the tests after it."""
    from app.main import _log_no_query
    from uvicorn.logging import AccessFormatter

    line = AccessFormatter('%(client_addr)s "%(request_line)s" %(status_code)s', use_colors=False)
    for url in ("/api/cards?q=Quillfeather", "/api/admin/audit?q=Quillfeather&x=1", "/health"):
        args = ("127.0.0.1:5", "GET", url, "1.1", 200)  # what uvicorn logs, see its protocols/http
        rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
        assert _log_no_query(rec)
        assert f'"GET {url.split("?")[0]} HTTP/1.1"' in line.format(rec)
