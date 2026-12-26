"""Make the two printable guides again from the help pages. Run it after changing help.html or help-admin.html:

  python scripts/build_help_pdf.py        (needs requirements-dev.txt and: python -m playwright install chromium)

The PDFs are printed from the pages themselves, so both say the same."""

import functools, http.server, os, threading
from playwright.sync_api import sync_playwright

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
GUIDES = {"help": "GAC-Card-Scanner-Reviewer-Guide", "help-admin": "GAC-Card-Scanner-Admin-Guide"}
CSS = """header.top, .draftnote, .skip, .foot, .guide hr { display: none !important }
body { background: #fff } .guide h2, .guide h3 { break-after: avoid } .guide figure, .guide tr, .guide li { break-inside: avoid }
.guide figure img { max-height: 3.6in; box-shadow: none }"""
# On paper nothing can be opened: show the "More" parts. Links to other pages of the app have no address outside it.
PREPARE = """async () => {
  document.querySelectorAll("details").forEach(d => (d.open = true));
  document.querySelectorAll('a[href^="/"]').forEach(a => a.removeAttribute("href"));
  const pics = [...document.images];
  pics.forEach(i => (i.loading = "eager"));
  await Promise.all(pics.map(i => i.decode()));
  await document.fonts.ready;
}"""
FOOT = (
    '<div style="font-size:8px;width:100%;margin:0 .6in;display:flex;justify-content:space-between"><span class="title">'
    '</span><span><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=APP))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        b = p.chromium.launch()
        for page_name, pdf in GUIDES.items():
            pg = b.new_page()
            pg.goto(f"http://127.0.0.1:{srv.server_port}/static/ui/{page_name}.html", wait_until="load")
            pg.add_style_tag(content=CSS)
            pg.evaluate(PREPARE)
            pg.pdf(
                path=os.path.join(APP, "static", "ui", pdf + ".pdf"),
                format="Letter",
                print_background=True,
                display_header_footer=True,
                header_template="<span></span>",
                footer_template=FOOT,
                margin=dict(top="0.6in", bottom="0.7in", left="0.6in", right="0.6in"),
            )
        b.close()
    srv.shutdown()


if __name__ == "__main__":
    main()
