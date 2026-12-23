"""Pulls every Bellhaven location from the public website.

Locations are discovered two ways: the paginated directory, and any /communities/<slug>
link on the home and about pages (new acquisitions can be announced before the directory
is updated).
"""
import re
from html.parser import HTMLParser

import config
import net

LINK = re.compile(r'href="(/communities/[^"?#]+)"')
NEXT = re.compile(r'href="(/communities\?page=\d+)"[^>]*>\s*Next')
COUNT = re.compile(r"(\d+) communities listed")
CITY_LINE = re.compile(r"^(.*),\s*([A-Z]{2})\s+(\d{5})(?:-\d{4})?$")


class ScrapeError(RuntimeError):
    pass


def fetch(path):
    try:
        return net.request(config.SITE_BASE + path)
    except OSError as e:  # URLError and HTTPError are both OSErrors
        raise ScrapeError(f"{path}: {e}") from e


class DetailParser(HTMLParser):
    """Reads the <h1> and the <dt>/<dd> pairs of a community page."""

    def __init__(self):
        super().__init__()
        self.name, self.fields = "", {}
        self._tag = self._label = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "dt", "dd"):
            self._tag = tag
            if tag == "dt":
                self._label = ""
            if tag == "dd":
                self.fields[self._label] = [""]
        elif self._tag == "dd" and tag in ("br", "span"):
            self.fields[self._label].append("")

    def handle_endtag(self, tag):
        if tag == self._tag:
            self._tag = None

    def handle_data(self, data):
        if self._tag == "h1":
            self.name += data
        elif self._tag == "dt":
            self._label += data
        elif self._tag == "dd":
            self.fields[self._label][-1] += data


def parse_detail(html, slug):
    p = DetailParser()
    p.feed(html)
    get = lambda k: [v.strip() for v in p.fields.get(k, []) if v.strip()]
    address = get("Address")
    m = CITY_LINE.match(address[-1]) if address else None
    if not p.name.strip() or not m:
        raise ScrapeError(f"{slug}: page layout changed, could not read name/address")
    return {
        "slug": slug,
        "url": f"{config.SITE_BASE}/communities/{slug}",
        "name": p.name.strip(),
        "street": ", ".join(address[:-1]),
        "city": m[1], "state": m[2], "zip": m[3],
        "care": get("Care Offerings"),
        "administrator": " ".join(get("Administrator")),
        "phone": " ".join(get("Phone")),
    }


def scrape():
    directory, listed, path = [], None, "/communities"
    while path:
        html = fetch(path)
        if m := COUNT.search(html):
            listed = int(m[1])
        directory += LINK.findall(html)
        m = NEXT.search(html)
        path = m[1] if m else None
    directory = list(dict.fromkeys(directory))
    # Refuse to continue on a partial scrape: missing pages would look like closed facilities.
    if not directory or (listed is not None and listed != len(directory)):
        raise ScrapeError(f"directory says {listed} communities but {len(directory)} were found")

    extra = [l for page in ("/", "/about") for l in LINK.findall(fetch(page))]
    locations = []
    for link in dict.fromkeys(directory + extra):
        loc = parse_detail(fetch(link), link.rsplit("/", 1)[1])
        loc["in_directory"] = link in directory
        locations.append(loc)
    return locations


if __name__ == "__main__":
    for l in scrape():
        print("|".join([l["name"], l["street"], l["city"], l["state"], l["zip"],
                        ", ".join(l["care"]), l["administrator"], l["phone"],
                        "" if l["in_directory"] else "NOT IN DIRECTORY"]))
