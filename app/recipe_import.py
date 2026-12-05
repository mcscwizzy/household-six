"""Explicit, bounded import of Recipe JSON-LD from public HTTPS pages."""
from html.parser import HTMLParser
import json

from app import calendar_subscriptions


MAX_JSONLD_SCRIPTS = 20
MAX_JSONLD_SCRIPT_CHARS = 20_000


class _RecipeJSONLDParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = []
        self._remaining_scripts = MAX_JSONLD_SCRIPTS
        self._current = None

    def handle_starttag(self, tag, attrs):
        if self._current is not None or tag.casefold() != "script" or self._remaining_scripts <= 0:
            return
        attributes = {name.casefold(): value for name, value in attrs if name}
        content_type = (attributes.get("type") or "").split(";", 1)[0].strip().casefold()
        if content_type != "application/ld+json":
            return
        self._remaining_scripts -= 1
        self._current = []

    def handle_endtag(self, tag):
        if tag.casefold() != "script" or self._current is None:
            return
        text = "".join(self._current)
        self._current = None
        if len(text) > MAX_JSONLD_SCRIPT_CHARS:
            return
        try:
            json.loads(text)
        except (TypeError, ValueError):
            return
        self.scripts.append(text)

    def handle_data(self, data):
        if self._current is None:
            return
        if sum(map(len, self._current)) + len(data) > MAX_JSONLD_SCRIPT_CHARS:
            # Keep only a sentinel so the script is rejected at its closing tag.
            self._current[:] = [" " * (MAX_JSONLD_SCRIPT_CHARS + 1)]
            return
        self._current.append(data)


def jsonld_scripts_from_html(body):
    """Return valid, bounded JSON-LD script bodies from a bounded HTML response."""
    if not isinstance(body, bytes) or not body or len(body) > calendar_subscriptions.MAX_FEED_BYTES:
        return []
    try:
        html = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    parser = _RecipeJSONLDParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        return parser.scripts
    return parser.scripts


def fetch_recipe_jsonld(url):
    """Fetch one explicitly supplied public URL and return its JSON-LD scripts."""
    body = calendar_subscriptions.fetch_public_page(url)
    return jsonld_scripts_from_html(body)
