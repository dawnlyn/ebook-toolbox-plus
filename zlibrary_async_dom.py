"""Page parsing and pagination for the asynchronous Z-Library client.

Every selector here mirrors the site's server-rendered markup. Parsing works on
an in-memory HTML string only; nothing in this module opens a file or writes to
the working directory.

Paginator state (``storage``, ``page``, ``total``, ``_pos``) lives on the
instance, so two paginators fetched concurrently never observe each other's
pages.
"""

from __future__ import annotations

from bs4 import BeautifulSoup
from urllib.parse import quote

from zlibrary_async_const import (
    NO_BOOKLISTS_TEXT,
    NO_DOWNLOADS_TEXT,
    ParseFailed,
    clamp_count,
)



def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html or "", "lxml")


def page_html(response: dict, url: str) -> str:
    """Return the body of a successful response, raising on a hard HTTP failure."""
    status = response.get("status")
    if status not in (None, 200):
        raise ParseFailed("HTTP %s for %s" % (status, url), http_status=status)
    return response.get("html") or ""


def _text(node) -> str:
    return node.get_text(strip=True) if node is not None else ""


def _split_semicolon(value: str) -> list:
    return [chunk.strip() for chunk in (value or "").split(";") if chunk.strip()]


def _pages_total(soup) -> int:
    for script in soup.find_all("script"):
        text = script.string or script.get_text() or ""
        if "var pagerOptions" in text:
            marker = "pagesTotal: "
            position = text.find(marker)
            if position >= 0:
                raw = text[position + len(marker):].split(",")[0].strip()
                try:
                    return int(raw)
                except ValueError:
                    return 0
    return 0


def parse_search_page(html: str, mirror: str) -> dict:
    """Return ``{"items": [...], "total": int}`` for a search result page."""
    soup = _soup(html)
    box = soup.find("div", {"id": "searchResultBox"})
    if box is None:
        raise ParseFailed("Could not parse book list.")

    if soup.find("div", {"class": "notFound"}) is not None:
        return {"items": [], "total": _pages_total(soup)}

    items = []
    for holder in box.find_all("div", {"class": "book-item"}):
        card = holder.find("z-bookcard")
        if card is None:
            continue
        cover = card.find("img")
        if cover is None:
            continue

        item = BookItem(mirror=mirror)
        item["id"] = card.get("id")
        item["isbn"] = card.get("isbn")

        href = card.get("href")
        if href:
            item["url"] = "%s%s" % (mirror, href)
        inner = cover.find("img")
        item["cover"] = (inner or cover).get("data-src")

        publisher = card.get("publisher")
        if publisher:
            item["publisher"] = publisher.strip()

        author_slot = card.find("div", {"slot": "author"})
        if author_slot and author_slot.get_text(strip=True):
            item["authors"] = _split_semicolon(author_slot.get_text())

        title_slot = card.find("div", {"slot": "title"})
        if title_slot and title_slot.get_text(strip=True):
            item["name"] = title_slot.get_text(strip=True)

        for attribute, key in (
            ("year", "year"),
            ("language", "language"),
            ("extension", "extension"),
            ("filesize", "size"),
            ("rating", "rating"),
            ("quality", "quality"),
            ("download", "download_url"),
        ):
            value = card.get(attribute)
            if value:
                item[key] = value.strip() if isinstance(value, str) else value

        if item.get("download_url") and not str(item["download_url"]).startswith("http"):
            item["download_url"] = "%s%s" % (mirror, item["download_url"])

        items.append(item)

    return {"items": items, "total": _pages_total(soup)}


def parse_book_detail(html: str, mirror: str, url: str = "") -> dict:
    """Return the detail fields of one book page, including ``download_url``."""
    soup = _soup(html)
    wrap = soup.find("div", {"class": "cardBooks"})
    if wrap is None:
        raise ParseFailed("Failed to parse %s" % url)

    cover_tag = soup.find("z-cover")
    if cover_tag is None:
        raise ParseFailed("Failed to find zcover in %s" % url)

    parsed = {"url": url}

    column = wrap.find("div", {"class": "col-sm-9"})
    if column is not None:
        authors = []
        for anchor in column.find_all("a"):
            authors.append({
                "author": anchor.get_text(strip=True),
                "author_url": "%s%s" % (mirror, quote(anchor.get("href") or "")),
            })
        if authors:
            parsed["authors"] = authors

    title = cover_tag.get("title")
    if isinstance(title, list):
        title = title[0] if title else ""
    if title:
        parsed["name"] = title.strip()

    image = cover_tag.find("img", {"class": "image"})
    if image is not None:
        parsed["cover"] = image.get("src")

    description = wrap.find("div", {"id": "bookDescriptionBox"})
    if description is not None:
        parsed["description"] = description.get_text(strip=True)

    details = wrap.find("div", {"class": "bookDetailsBox"})
    if details is not None:
        for prop in ("year", "edition", "publisher", "language"):
            holder = details.find("div", {"class": "property_" + prop})
            if holder is not None:
                value = holder.find("div", {"class": "property_value"})
                if value is not None:
                    parsed[prop] = value.get_text(strip=True)

        for isbn in details.find_all("div", {"class": "property_isbn"}):
            label = isbn.find("div", {"class": "property_label"})
            value = isbn.find("div", {"class": "property_value"})
            if label is not None and value is not None:
                parsed[label.get_text(strip=True).strip(":")] = value.get_text(strip=True)

        categories = details.find("div", {"class": "property_categories"})
        if categories is not None:
            value = categories.find("div", {"class": "property_value"})
            if value is not None:
                link = value.find("a")
                parsed["categories"] = value.get_text(strip=True)
                if link is not None:
                    parsed["categories_url"] = "%s%s" % (mirror, link.get("href"))

        file_box = details.find("div", {"class": "property__file"})
        if file_box is not None:
            # Newlines between the label and the value are significant here.
            chunks = file_box.get_text().strip().split(",")
            if len(chunks) >= 2:
                lines = chunks[0].split("\n")
                parsed["extension"] = lines[1] if len(lines) > 1 else ""
                parsed["size"] = chunks[1].strip()

    rating = wrap.find("div", {"class": "book-rating"})
    if rating is not None:
        parsed["rating"] = "".join(
            part for part in rating.get_text().replace("\n", "").split(" ") if part
        )

    button = soup.find("a", {"class": "addDownloadedBook"})
    if button is not None:
        if "unavailable" in button.get_text(strip=True).lower():
            parsed["download_url"] = "Unavailable (use tor to download)"
        else:
            parsed["download_url"] = "%s%s" % (mirror, button.get("href"))

    return parsed


def parse_limits_html(html: str, url: str = "") -> dict:
    """Return the daily download counters rendered on the downloads page."""
    soup = _soup(html)
    stats = soup.find("div", {"class": "dstats-info"})
    if stats is None:
        raise ParseFailed("Could not parse download limit at url: %s" % url)

    counter = stats.find("div", {"class": "d-count"})
    if counter is None:
        raise ParseFailed("Could not parse download limit info at url: %s" % url)

    parts = counter.get_text(strip=True).split("/")
    try:
        used, allowed = int(parts[0]), int(parts[1])
    except (IndexError, ValueError) as exc:
        raise ParseFailed("Unexpected download limit format at url: %s" % url) from exc

    reset = stats.find("div", {"class": "d-reset"})
    return {
        "daily_amount": used,
        "daily_allowed": allowed,
        "daily_remaining": allowed - used,
        "daily_reset": reset.get_text(strip=True) if reset is not None else "",
    }


def parse_download_history_page(html: str, mirror: str) -> list:
    soup = _soup(html)
    box = soup.find("div", {"class": "dstats-content"})
    if box is None:
        raise ParseFailed("Could not parse downloads list.")

    notice = box.find("p")
    if notice is not None and NO_DOWNLOADS_TEXT in notice.get_text(strip=True):
        return []

    rows = []
    for row in box.find_all("tr", {"class": "dstats-row"}):
        item = BookItem(mirror=mirror)
        item["name"] = _text(row.find("div", {"class": "book-title"}))

        # The date cell carries the same date twice (wide and narrow layouts)
        # plus a separate time paragraph; take the wide form and keep time apart.
        cell = row.find("td", {"class": "lg-w-120"})
        if cell is not None:
            wide = cell.find("span", {"class": "hidden-xs"})
            if wide is not None:
                item["date"] = wide.get_text(strip=True)
                moment = cell.find("p")
                if moment is not None:
                    item["time"] = moment.get_text(strip=True)
            else:
                item["date"] = cell.get_text(" ", strip=True)

        anchor = row.find("a")
        if anchor is not None:
            item["url"] = "%s%s" % (mirror, anchor.get("href"))
        rows.append(item)
    return rows


def parse_booklist_page(html: str, mirror: str) -> dict:
    """Return ``{"items": [...], "total": int}`` for a booklist search page."""
    soup = _soup(html)

    notice = soup.find("div", {"class": "cBox1"})
    if notice is not None and NO_BOOKLISTS_TEXT in notice.get_text(strip=True):
        return {"items": [], "total": _pages_total(soup)}

    cards = soup.find_all("z-booklist")
    if not cards:
        raise ParseFailed("Could not find the booklists.")

    items = []
    for index, card in enumerate(cards, start=1):
        name = card.get("topic")
        if not name:
            raise ParseFailed(
                "Could not parse %d-th booklist at url" % index
            )

        entry = BooklistItem(mirror=mirror)
        entry["name"] = name.strip()
        href = card.get("href")
        if href:
            entry["url"] = "%s%s" % (mirror, href)
        for attribute, key in (
            ("description", "description"),
            ("authorprofile", "author"),
            ("quantity", "count"),
            ("views", "views"),
        ):
            value = card.get(attribute)
            if value:
                entry[key] = value.strip()

        covers = []
        for anchor in card.find_all("a"):
            preview = BookItem(mirror=mirror)
            preview["url"] = "%s%s" % (mirror, anchor.get("href"))
            preview["name"] = ""
            cover = anchor.find("z-cover")
            if cover is not None:
                if cover.get("id"):
                    preview["id"] = cover.get("id").strip()
                if cover.get("author"):
                    preview["author"] = cover.get("author").strip()
                if cover.get("title"):
                    preview["name"] = cover.get("title").strip()
                for image in cover.find_all("img"):
                    if image.get("data-src") and "cover" not in entry:
                        entry["cover"] = image.get("data-src")
            covers.append(preview)
        entry["books_lazy"] = covers

        items.append(entry)

    return {"items": items, "total": _pages_total(soup)}


def parse_booklist_books_json(payload: str, mirror: str) -> dict:
    """Return ``{"items": [...], "total": int}`` from the booklist books feed."""
    import json

    try:
        document = json.loads(payload)
    except ValueError as exc:
        raise ParseFailed("Booklist books payload is not valid JSON") from exc

    items = []
    for record in document.get("books", []):
        book = record.get("book", {}) if isinstance(record, dict) else {}
        item = BookItem(mirror=mirror)
        item["id"] = book.get("id")
        item["isbn"] = book.get("identifier")
        href = book.get("href")
        if href:
            item["url"] = "%s%s" % (mirror, href)
        item["cover"] = book.get("cover")
        item["name"] = book.get("title")
        item["publisher"] = book.get("publisher")
        author = book.get("author")
        item["authors"] = [part.strip() for part in (author or "").split(",") if part.strip()]
        item["year"] = book.get("year")
        item["language"] = book.get("language")
        item["extension"] = book.get("extension")
        item["size"] = book.get("filesizeString")
        item["rating"] = book.get("qualityScore")

        download = book.get("download")
        if download:
            item["download_url"] = (
                download if str(download).startswith("http") else "%s%s" % (mirror, download)
            )
        items.append(item)

    pagination = document.get("pagination", {}) or {}
    return {"items": items, "total": int(pagination.get("total_pages") or 0)}


class BookItem(dict):
    """A book as seen in a listing; ``fetch()`` loads its detail page."""

    def __init__(self, mirror: str, transport=None):
        super().__init__()
        self.mirror = mirror
        self._transport = transport
        self.parsed = None

    def set_transport(self, transport):
        self._transport = transport

    async def fetch(self) -> dict:
        if self._transport is None:
            raise ParseFailed("Instance of BookItem does not contain a request method.")
        url = self.get("url") or ""
        html = (await self._transport.fetch(url))["html"]
        self.parsed = parse_book_detail(html, self.mirror, url)
        return self.parsed


class Paginator:
    """Page-cached cursor over a server-rendered listing."""

    def __init__(self, url: str, count: int, transport, mirror: str):
        self.url = url
        self.count = clamp_count(count)
        self._transport = transport
        self.mirror = mirror
        self.storage: dict[int, list] = {1: []}
        self.page = 1
        self.total = 0
        self.result: list = []
        self._pos = 0

    def __repr__(self):
        return "<%s [%s], count %s, len(result): %s, pages in storage: %s>" % (
            type(self).__name__, self.url, self.count, len(self.result), len(self.storage)
        )

    async def init(self):
        self._apply(await self.fetch_page())
        return self

    async def fetch_page(self) -> str:
        response = await self._transport.fetch(self._page_url())
        return page_html(response, self._page_url())

    def _page_url(self) -> str:
        return "%s&page=%d" % (self.url, self.page)

    def _apply(self, payload: str) -> None:
        raise NotImplementedError

    def _ensure_page(self) -> list:
        return self.storage.setdefault(self.page, [])

    async def next(self) -> list:
        if self._pos >= len(self._ensure_page()):
            await self.next_page()
        page_items = self._ensure_page()
        self.result = page_items[self._pos:self._pos + self.count]
        self._pos += self.count
        return self.result

    async def prev(self) -> list:
        self._pos -= self.count
        if self._pos < 1:
            await self.prev_page()
        subtract = self._pos - self.count
        if subtract < 0:
            subtract = 0
        if self._pos <= 0:
            self._pos = self.count
        self.result = self._ensure_page()[subtract:self._pos]
        return self.result

    async def next_page(self) -> None:
        if self.page < self.total:
            self.page += 1
            self._pos = 0
        else:
            self._pos -= self.count
            if self._pos < 0:
                self._pos = 0
        if not self.storage.get(self.page):
            self._apply(await self.fetch_page())

    async def prev_page(self) -> None:
        if self.page > 1:
            self.page -= 1
        else:
            self._pos = 0
            return
        if not self.storage.get(self.page):
            self._apply(await self.fetch_page())
        self._pos = len(self._ensure_page())

    def to_dict(self) -> dict:
        return {
            "page": self.page,
            "total": self.total,
            "count": self.count,
            "items": [dict(item) for item in self.result],
        }


class SearchPaginator(Paginator):
    def _apply(self, payload: str) -> None:
        parsed = parse_search_page(payload, self.mirror)
        self.storage[self.page] = parsed["items"]
        if parsed["total"]:
            self.total = parsed["total"]


class BooklistPaginator(Paginator):
    def _apply(self, payload: str) -> None:
        parsed = parse_booklist_page(payload, self.mirror)
        self.storage[self.page] = parsed["items"]
        if parsed["total"]:
            self.total = parsed["total"]


class DownloadsPaginator(Paginator):
    """Whole-page cursor: the downloads table exposes no total page count."""

    def _apply(self, payload: str) -> None:
        self.storage[self.page] = parse_download_history_page(payload, self.mirror)
        self.result = self.storage[self.page]


class BooklistItem(dict):
    """One booklist card; ``fetch()`` prepares its book feed, then page through it."""

    def __init__(self, mirror: str, transport=None, count: int = 10):
        super().__init__()
        self.mirror = mirror
        self._transport = transport
        self.count = clamp_count(count)
        self.storage: dict[int, list] = {1: []}
        self.page = 1
        self.total = 0
        self.result: list = []
        self._pos = 0
        self._feed_url = ""
        self.parsed = None

    def set_transport(self, transport):
        self._transport = transport

    async def fetch(self) -> dict:
        url = self.get("url") or ""
        parts = url.rstrip("/").split("/")
        if len(parts) < 2:
            raise ParseFailed("Booklist url has no id: %s" % url)
        list_id = parts[-2]
        self._feed_url = "%s/papi/booklist/%s/get-books" % (self.mirror, list_id)
        await self.init()
        self.parsed = {"url": url, "name": self.get("name", "")}
        return self.parsed

    async def init(self):
        self._apply(await self.fetch_page())
        return self

    async def fetch_page(self) -> str:
        if self._transport is None:
            raise ParseFailed("Instance of BooklistItem does not contain a request method.")
        if not self._feed_url:
            raise ParseFailed("Booklist feed url is not resolved yet; call fetch() first.")
        feed = "%s/%d" % (self._feed_url, self.page)
        return page_html(await self._transport.fetch(feed), feed)

    def _apply(self, payload: str) -> None:
        parsed = parse_booklist_books_json(payload, self.mirror)
        self.storage[self.page] = parsed["items"]
        if parsed["total"]:
            self.total = parsed["total"]

    async def next(self) -> list:
        if self._pos >= len(self.storage.setdefault(self.page, [])):
            await self.next_page()
        page_items = self.storage.setdefault(self.page, [])
        self.result = page_items[self._pos:self._pos + self.count]
        self._pos += self.count
        return self.result

    async def next_page(self) -> None:
        if self.page < self.total:
            self.page += 1
            self._pos = 0
        else:
            self._pos -= self.count
            if self._pos < 0:
                self._pos = 0
        if not self.storage.get(self.page):
            self._apply(await self.fetch_page())

    def to_dict(self) -> dict:
        return {
            "name": self.get("name", ""),
            "url": self.get("url", ""),
            "page": self.page,
            "total": self.total,
            "items": [dict(item) for item in self.result],
        }
