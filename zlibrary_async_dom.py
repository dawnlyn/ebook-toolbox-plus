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


def _abs(mirror: str, href: str) -> str:
    if href.startswith("http"):
        return href
    return href if href.startswith(mirror) else "%s%s" % (mirror, href if href.startswith("/") else "/" + href)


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

    items = _extract_cards(box.find_all("div", {"class": "book-item"}), mirror)
    return {"items": items, "total": _pages_total(soup)}


def _extract_cards(holder_list, mirror: str) -> list:
    """Read book cards out of the listing markup shared by search and booklist pages."""
    items = []
    for holder in holder_list:
        card = holder if holder.name == "z-bookcard" else holder.find("z-bookcard")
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
    return items


def parse_booklist_detail(html: str, mirror: str) -> dict:
    """Return ``{"items": [...], "total": int}`` for a booklist detail page."""
    soup = _soup(html)
    notice = soup.find("div", {"class": "notFound"})
    if notice is not None:
        return {"items": [], "total": _pages_total(soup)}

    cards = soup.find_all("z-bookcard")
    if not cards:
        raise ParseFailed("Could not find the booklist books.")

    return {"items": _extract_cards(cards, mirror), "total": _pages_total(soup)}


PICKER_CLASSES = ("no-category-wrap", "categoriesFilter")


def _in_category_picker(anchor) -> bool:
    """True when the link is one of the picker options rather than a book category."""
    for node in anchor.parents:
        classes = node.get("class") if hasattr(node, "get") else None
        if classes and any(name in classes for name in PICKER_CLASSES):
            return True
    return False


def book_categories(value, mirror: str) -> dict:
    """Return the categories of the book itself from a ``property_value`` box.

    A page whose book has no category renders the site-wide "Add a category"
    picker inside the very same box. Those option links are not the book's
    categories, so they are skipped instead of read as one long list.
    """
    picker_present = (
        value.find("span", {"class": "no-category-wrap"}) is not None
        or value.find("li", {"class": "categoriesFilter"}) is not None
    )

    names = []
    first_url = ""
    for anchor in value.find_all("a", href=True):
        href = anchor.get("href") or ""
        if not href.startswith("/categor"):
            continue
        if _in_category_picker(anchor):
            continue
        label = anchor.get_text(strip=True)
        if label:
            names.append(label)
        if not first_url:
            first_url = "%s%s" % (mirror, href)

    if not picker_present and not names:
        label = value.get_text(strip=True)
        if label:
            names = [label]

    parsed = {}
    if names:
        parsed["categories"] = " / ".join(names)
    if first_url:
        parsed["categories_url"] = first_url
    return parsed


def ipfs_identifiers(value) -> dict:
    """Read the copy icons of an IPFS row: one plain CID and one Blake2b CID."""
    parsed = {}
    for icon in value.find_all("span", class_="z-copy-icon"):
        cid = (icon.get("data-copy") or "").strip()
        if not cid:
            continue
        key = "ipfs_cid_blake2b" if "blake2b" in icon.get_text(strip=True).lower() else "ipfs_cid"
        parsed[key] = cid
    return parsed


def detail_properties(details, mirror: str) -> dict:
    """Read every ``property_*`` row the details box exposes.

    Rows are keyed by their own property name, so a page that carries extra
    fields (content type, pages, series, IPFS) contributes them too. The ISBN
    row repeats under several labels, so those keep the label as the key.
    """
    parsed = {}
    for box in details.find_all("div", class_=True):
        classes = box.get("class") or []
        name = next((token[9:] for token in classes if token.startswith("property_")), "")
        if name in ("", "label", "value", "language_year"):
            continue

        value = box.find(class_="property_value")
        if value is None:
            continue

        if name == "categories":
            parsed.update(book_categories(value, mirror))
            continue
        if name == "ipfs_cid":
            parsed.update(ipfs_identifiers(value))
            continue

        text = value.get_text(" ", strip=True)
        if not text:
            continue

        if name == "file":
            extension, _, size = text.partition(",")
            parsed["extension"] = extension.strip().lower()
            parsed["size"] = size.strip()
            continue

        if name == "isbn":
            label = box.find(class_="property_label")
            key = label.get_text(strip=True).strip(":") if label is not None else "ISBN"
        else:
            key = name
        parsed[key] = text

    return parsed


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

    column = wrap.find("div", {"class": "col-sm-9"}) or soup.find("i", {"class": "authors"})
    if column is not None:
        authors = []
        for anchor in column.find_all("a"):
            authors.append({
                "author": anchor.get_text(strip=True),
                "author_url": _abs(mirror, anchor.get("href") or ""),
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
        parsed.update(detail_properties(details, mirror))

    rating = wrap.find("div", {"class": "book-rating"})
    if rating is not None:
        parsed["rating"] = "".join(
            part for part in rating.get_text().replace("\n", "").split(" ") if part
        )

    button = _main_download_button(soup)
    if button is not None:
        label = button.get_text(" ", strip=True)
        if "unavailable" in label.lower():
            parsed["download_url"] = "Unavailable (use tor to download)"
        else:
            href = button.get("href") or ""
            parsed["download_url"] = href if href.startswith("http") else "%s%s" % (mirror, href)

        # The button reads like "pdf , 11.80 MB": the format and size live in its text.
        chunks = [part.strip() for part in label.split(",") if part.strip()]
        if chunks:
            parsed["extension"] = chunks[0]
        if len(chunks) > 1:
            parsed["size"] = chunks[1]

    return parsed


def _main_download_button(soup):
    """The real download button, skipping the reader shortcut that shares its class."""
    for anchor in soup.find_all("a", {"class": "dlButton"}):
        if "reader-link" in (anchor.get("class") or []):
            continue
        return anchor
    return soup.find("a", {"class": "addDownloadedBook"})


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

        # 行上的 data-item_id 就是站点的数字书号（实测与 /eapi/book/<token> 的 book.id 一致）
        item_id = row.get("data-item_id")
        if item_id:
            item["id"] = item_id.strip()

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

        title_anchor = row.find("div", {"class": "book-title"})
        book_link = title_anchor.find("a") if title_anchor is not None else row.find("a")
        if book_link is not None:
            item["url"] = _abs(mirror, book_link.get("href") or "")

        entry = row.find("a", href=lambda value: value and "/dl/" in value)
        if entry is not None:
            item["download_url"] = _abs(mirror, entry.get("href"))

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

        entry = {}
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
