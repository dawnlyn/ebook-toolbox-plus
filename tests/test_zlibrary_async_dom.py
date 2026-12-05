import asyncio
import json
import os
import tempfile
import unittest

import zlibrary_async_dom as dom
from zlibrary_async_const import ParseFailed


MIRROR = "https://z-library.sk"

PAGER = "<script>var pagerOptions = { currentPage: 1, pagesTotal: %d, url: '/s/x' };</script>"


def book_card(bid, title, author, ext, size, quality="VP", isbn=None):
    return """<div class="book-item"><z-bookcard id="%s"%s href="/book/%s/slug.html"
      extension="%s" filesize="%s" quality="%s" year="1942" language="french" rating="4.2"
      publisher="Gallimard">
      <img data-src="https://covers.example/%s.jpg">
      <div slot="author">%s</div><div slot="title">%s</div>
    </z-bookcard></div>""" % (
        bid, (' isbn="%s"' % isbn) if isbn else "", bid, ext, size, quality, bid, author, title
    )


SEARCH_HTML = "<html><body><div id='searchResultBox'>%s</div>%s</body></html>" % (
    book_card("111", "L'Étranger", "Albert Camus; 某人", "epub", "1.2 MB", isbn="9781234567897")
    + book_card("222", "La Peste", "Albert Camus", "pdf", "3 MB")
    + book_card("333", "Le Mythe de Sisyphe", "Albert Camus", "mobi", "900 KB"),
    PAGER % 4,
)

NOTFOUND_HTML = ("<html><body><div id='searchResultBox'></div>"
                 "<div class='notFound'>Sorry, we can't find anything</div>%s</body></html>") % (PAGER % 0,)

BROKEN_HTML = "<html><body><div class='sidebar'>no result box here</div></body></html>"

DETAIL_HTML = """<html><body>
<div class="row cardBooks">
  <z-cover title="L'Étranger" id="111"><img class="image" src="https://covers.example/111.jpg"></z-cover>
  <div class="col-sm-9">
    <a href="/authors/1/albert-camus">Albert Camus</a>
    <a href="/authors/2/rogue">%20Rogue%20Name</a>
  </div>
  <div id="bookDescriptionBox">Roman existentialiste.</div>
  <div class="bookDetailsBox">
    <div class="property_year"><div class="property_label">Year</div><div class="property_value">1942</div></div>
    <div class="property_edition"><div class="property_value">2nd</div></div>
    <div class="property_publisher"><div class="property_value">Gallimard</div></div>
    <div class="property_language"><div class="property_value">French</div></div>
    <div class="property_isbn"><div class="property_label">ISBN-13:</div><div class="property_value">978-1234567897</div></div>
    <div class="property_categories"><div class="property_value"><a href="/categories/fiction">Fiction</a></div></div>
    <div class="property__file">Format
.epub, 1.2 MB</div>
  </div>
  <div class="book-rating">4 . 2 / 5</div>
</div>
<a class="btn btn-default addDownloadedBook" href="/dl/abc123">Download</a>
</body></html>"""

DETAIL_UNAVAILABLE_HTML = DETAIL_HTML.replace(
    '<a class="btn btn-default addDownloadedBook" href="/dl/abc123">Download</a>',
    '<a class="btn btn-default addDownloadedBook" href="/dl/abc123">unavailable</a>',
)

LIMITS_HTML = """<html><body><div class="dstats-info">
<div class="d-count">20/999</div><div class="d-reset">2 hours 5 minutes</div>
</div></body></html>"""
LIMITS_NO_COUNT_HTML = "<html><body><div class='dstats-info'>x</div></body></html>"
LIMITS_EMPTY_HTML = "<html><body><div class='other'>x</div></body></html>"

HISTORY_HTML = """<html><body><div class="dstats-content"><table>
<tr class="dstats-row"><td><div class="book-title"><a href="/book/aaa/x.html">局外人</a></div></td>
<td class="lg-w-120"><span class="hidden-xs">30.11.2026</span><span class="visible-xs">30.11.26</span><p>14:24</p><a href="/dl/aaa">dl</a></td></tr>
<tr class="dstats-row"><td><div class="book-title"><a href="/book/bbb/y.html">鼠疫</a></div></td>
<td class="lg-w-120"><span class="hidden-xs">01.12.2026</span></td></tr>
</table></div></body></html>"""
HISTORY_EMPTY_HTML = ("<html><body><div class='dstats-content'>"
                      "<p>Downloads not found</p></div></body></html>")
HISTORY_BROKEN_HTML = "<html><body><div class='nope'></div></body></html>"

BOOKLIST_HTML = """<html><body>
<z-booklist topic="译文经典" href="/booklist/9001/abcdef/slug.html" description="classic list"
  authorprofile="someone" quantity="128" views="9000">
  <a href="/book/aaa111/x.html"><z-cover id="aaa111" author="Camus" title="L'Étranger">
    <img data-src="https://covers.example/aaa111.jpg"></z-cover></a>
  <a href="/book/bbb222/y.html"><z-cover id="bbb222" title="La Peste"></z-cover></a>
</z-booklist>
<z-booklist topic="另壹单" href="/booklist/9002/fedcba/slug.html" quantity="7"></z-booklist>
%s
</body></html>""" % (PAGER % 3,)

BOOKLIST_NOTFOUND_HTML = ("<html><body><div class='cBox1'>"
                          "On your request nothing has been found</div></body></html>")
BOOKLIST_NO_CARDS_HTML = "<html><body><div class='other'></div></body></html>"
BOOKLIST_NO_TOPIC_HTML = "<html><body><z-booklist href='/booklist/1/x/y.html'></z-booklist></body></html>"

BOOKLIST_BOOKS_JSON = json.dumps({
    "books": [
        {"book": {"id": "111", "identifier": "9781234567897", "href": "/book/aaa/x.html",
                  "cover": "https://covers.example/111.jpg", "title": "L'Étranger",
                  "publisher": "Gallimard", "author": "Albert Camus, 某人", "year": "1942",
                  "language": "french", "extension": "epub", "filesizeString": "1.2 MB",
                  "qualityScore": "VP"}},
        {"book": {"id": "222", "title": "La Peste", "author": "Albert Camus",
                  "extension": "pdf", "filesizeString": "3 MB"}},
    ],
    "pagination": {"total_pages": 6, "page": 1},
})


class RecordingTransport:
    def __init__(self, pages):
        self.pages = list(pages)
        self.urls = []

    async def fetch(self, url, **kwargs):
        self.urls.append(url)
        if not self.pages:
            raise AssertionError("no scripted page left for %s" % url)
        return {"status": 200, "html": self.pages.pop(0), "cookies": {}, "transport": "fake"}


class ParseSearchPageTests(unittest.TestCase):
    def test_reads_card_attributes_from_the_custom_element(self):
        parsed = dom.parse_search_page(SEARCH_HTML, MIRROR)

        self.assertEqual(len(parsed["items"]), 3)
        self.assertEqual(parsed["total"], 4)

        first = parsed["items"][0]
        self.assertEqual(first["id"], "111")
        self.assertEqual(first["isbn"], "9781234567897")
        self.assertEqual(first["name"], "L'Étranger")
        self.assertEqual(first["authors"], ["Albert Camus", "某人"])
        self.assertEqual(first["extension"], "epub")
        self.assertEqual(first["size"], "1.2 MB")
        self.assertEqual(first["quality"], "VP")
        self.assertEqual(first["year"], "1942")
        self.assertEqual(first["publisher"], "Gallimard")
        self.assertEqual(first["url"], "%s/book/111/slug.html" % MIRROR)
        self.assertEqual(first["cover"], "https://covers.example/111.jpg")

    def test_nothing_found_is_an_empty_list_not_an_error(self):
        parsed = dom.parse_search_page(NOTFOUND_HTML, MIRROR)
        self.assertEqual(parsed["items"], [])

    def test_missing_result_box_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_search_page(BROKEN_HTML, MIRROR)

    def test_parsing_writes_nothing_to_the_working_directory(self):
        original = os.getcwd()
        scratch = tempfile.mkdtemp()
        try:
            os.chdir(scratch)
            parsed = dom.parse_search_page(SEARCH_HTML, MIRROR)
            self.assertEqual(len(parsed["items"]), 3)
            self.assertFalse(os.path.exists("test.html"))
            self.assertEqual(os.listdir(scratch), [])
        finally:
            os.chdir(original)


class ParseBookDetailTests(unittest.TestCase):
    def test_detail_fields_and_download_url(self):
        parsed = dom.parse_book_detail(DETAIL_HTML, MIRROR, "/book/111/slug.html")

        self.assertEqual(parsed["name"], "L'Étranger")
        self.assertEqual(parsed["cover"], "https://covers.example/111.jpg")
        self.assertEqual(parsed["year"], "1942")
        self.assertEqual(parsed["edition"], "2nd")
        self.assertEqual(parsed["publisher"], "Gallimard")
        self.assertEqual(parsed["language"], "French")
        self.assertEqual(parsed["ISBN-13"], "978-1234567897")
        self.assertEqual(parsed["categories"], "Fiction")
        self.assertEqual(parsed["categories_url"], "%s/categories/fiction" % MIRROR)
        self.assertEqual(parsed["extension"], ".epub")
        self.assertEqual(parsed["size"], "1.2 MB")
        self.assertEqual(parsed["rating"], "4.2/5")
        self.assertEqual(parsed["download_url"], "%s/dl/abc123" % MIRROR)
        self.assertEqual(parsed["authors"][0]["author"], "Albert Camus")
        self.assertEqual(parsed["authors"][1]["author_url"], "%s/authors/2/rogue" % MIRROR)

    def test_unavailable_button_yields_placeholder(self):
        parsed = dom.parse_book_detail(DETAIL_UNAVAILABLE_HTML, MIRROR, "u")
        self.assertEqual(parsed["download_url"], "Unavailable (use tor to download)")

    def test_missing_card_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_book_detail(BROKEN_HTML, MIRROR, "u")


class ParseLimitsTests(unittest.TestCase):
    def test_counter_and_reset(self):
        limits = dom.parse_limits_html(LIMITS_HTML, "u")
        self.assertEqual(limits, {
            "daily_amount": 20,
            "daily_allowed": 999,
            "daily_remaining": 979,
            "daily_reset": "2 hours 5 minutes",
        })

    def test_missing_reset_is_blank(self):
        html = LIMITS_HTML.replace('<div class="d-reset">2 hours 5 minutes</div>', "")
        self.assertEqual(dom.parse_limits_html(html, "u")["daily_reset"], "")

    def test_malformed_counter_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_limits_html(LIMITS_NO_COUNT_HTML, "u")
        with self.assertRaises(ParseFailed):
            dom.parse_limits_html(LIMITS_EMPTY_HTML, "u")


class ParseDownloadHistoryTests(unittest.TestCase):
    def test_rows(self):
        rows = dom.parse_download_history_page(HISTORY_HTML, MIRROR)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "局外人")
        self.assertEqual(rows[0]["url"], "%s/book/aaa/x.html" % MIRROR)
        self.assertEqual(rows[0]["date"], "30.11.2026")
        self.assertEqual(rows[0]["time"], "14:24")
        self.assertEqual(rows[1]["date"], "01.12.2026")
        self.assertNotIn("time", rows[1])

    def test_empty_notice_is_empty_list(self):
        self.assertEqual(dom.parse_download_history_page(HISTORY_EMPTY_HTML, MIRROR), [])

    def test_missing_box_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_download_history_page(HISTORY_BROKEN_HTML, MIRROR)


class ParseBooklistTests(unittest.TestCase):
    def test_cards_and_carousel(self):
        parsed = dom.parse_booklist_page(BOOKLIST_HTML, MIRROR)

        self.assertEqual(len(parsed["items"]), 2)
        self.assertEqual(parsed["total"], 3)
        first = parsed["items"][0]
        self.assertEqual(first["name"], "译文经典")
        self.assertEqual(first["url"], "%s/booklist/9001/abcdef/slug.html" % MIRROR)
        self.assertEqual(first["description"], "classic list")
        self.assertEqual(first["author"], "someone")
        self.assertEqual(first["count"], "128")
        self.assertEqual(first["views"], "9000")
        self.assertEqual(first["cover"], "https://covers.example/aaa111.jpg")
        self.assertEqual(len(first["books_lazy"]), 2)
        self.assertEqual(first["books_lazy"][0]["id"], "aaa111")
        self.assertEqual(first["books_lazy"][0]["name"], "L'Étranger")
        self.assertEqual(parsed["items"][1]["name"], "另壹单")

    def test_nothing_found_is_empty(self):
        self.assertEqual(dom.parse_booklist_page(BOOKLIST_NOTFOUND_HTML, MIRROR)["items"], [])

    def test_no_cards_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_booklist_page(BOOKLIST_NO_CARDS_HTML, MIRROR)

    def test_card_without_topic_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_booklist_page(BOOKLIST_NO_TOPIC_HTML, MIRROR)

    def test_books_feed(self):
        parsed = dom.parse_booklist_books_json(BOOKLIST_BOOKS_JSON, MIRROR)

        self.assertEqual(parsed["total"], 6)
        self.assertEqual(len(parsed["items"]), 2)
        first = parsed["items"][0]
        self.assertEqual(first["name"], "L'Étranger")
        self.assertEqual(first["isbn"], "9781234567897")
        self.assertEqual(first["authors"], ["Albert Camus", "某人"])
        self.assertEqual(first["size"], "1.2 MB")
        self.assertEqual(first["rating"], "VP")
        self.assertEqual(first["url"], "%s/book/aaa/x.html" % MIRROR)

    def test_invalid_json_raises(self):
        with self.assertRaises(ParseFailed):
            dom.parse_booklist_books_json("<html>not json</html>", MIRROR)


class PaginatorTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)


    def test_count_is_clamped(self):
        transport = RecordingTransport([SEARCH_HTML])
        self.assertEqual(dom.SearchPaginator("u", 0, transport, MIRROR).count, 1)
        self.assertEqual(dom.SearchPaginator("u", 500, transport, MIRROR).count, 50)
        self.assertEqual(dom.SearchPaginator("u", 10, transport, MIRROR).count, 10)

    def test_first_page_and_next_loads_page_two(self):
        second = "<html><body><div id='searchResultBox'>%s</div>%s</body></html>" % (
            book_card("999", "Second Page Book", "Author B", "epub", "2 MB"), PAGER % 4,
        )
        transport = RecordingTransport([SEARCH_HTML, second])
        paginator = dom.SearchPaginator("%s/s/biology?" % MIRROR, 10, transport, MIRROR)
        self.run_async(paginator.init())

        self.assertEqual(len(paginator.storage[1]), 3)
        self.assertEqual(paginator.result, [])
        self.assertEqual(paginator.page, 1)

        batch = self.run_async(paginator.next())
        self.assertEqual(len(batch), 3)
        self.assertEqual(paginator.page, 1)
        self.assertEqual(len(transport.urls), 1)

        self.run_async(paginator.next())
        self.assertEqual(paginator.page, 2)
        self.assertEqual([i["name"] for i in paginator.result], ["Second Page Book"])
        self.assertEqual(len(transport.urls), 2)

    def test_two_paginators_do_not_share_storage(self):
        alice = "<html><body><div id='searchResultBox'>%s</div>%s</body></html>" % (
            book_card("a1", "Alice Book One", "A", "epub", "1 MB")
            + book_card("a2", "Alice Book Two", "A", "epub", "1 MB"), PAGER % 2)
        bob = "<html><body><div id='searchResultBox'>%s</div>%s</body></html>" % (
            book_card("b1", "Bob Book Only", "B", "pdf", "2 MB"), PAGER % 1)

        first = dom.SearchPaginator("u1", 10, RecordingTransport([alice]), MIRROR)
        second = dom.SearchPaginator("u2", 10, RecordingTransport([bob]), MIRROR)
        async def both():
            await asyncio.gather(first.init(), second.init())
            return await asyncio.gather(first.next(), second.next())

        self.run_async(both())

        names_first = {i["name"] for i in first.to_dict()["items"]}
        names_second = {i["name"] for i in second.to_dict()["items"]}
        self.assertEqual(len(names_first), 2)
        self.assertEqual(len(names_second), 1)
        self.assertTrue(names_first.isdisjoint(names_second))
        self.assertIsNot(first.storage, second.storage)

    def test_book_item_fetch_uses_transport(self):
        transport = RecordingTransport([SEARCH_HTML, DETAIL_HTML])
        paginator = dom.SearchPaginator("u", 10, transport, MIRROR)
        self.run_async(paginator.init())
        self.run_async(paginator.next())
        item = paginator.result[0]
        item.set_transport(transport)

        detail = self.run_async(item.fetch())
        self.assertEqual(detail["name"], "L'Étranger")
        self.assertIn("/dl/abc123", detail["download_url"])
        self.assertEqual(transport.urls[-1], "%s/book/111/slug.html" % MIRROR)

    def test_book_item_without_transport_raises(self):
        item = dom.BookItem(MIRROR)
        item["url"] = "%s/book/1/x.html" % MIRROR
        with self.assertRaises(ParseFailed):
            self.run_async(item.fetch())


class BooklistItemTests(unittest.TestCase):
    def run_async(self, coro):
        return asyncio.run(coro)

    def test_fetch_resolves_feed_from_the_second_url_segment(self):
        transport = RecordingTransport([BOOKLIST_BOOKS_JSON])
        entry = dom.BooklistItem(MIRROR, transport=transport)
        entry["url"] = "%s/booklist/9001/abcdef/slug.html" % MIRROR
        entry["name"] = "译文经典"

        summary = self.run_async(entry.fetch())
        self.assertEqual(summary["name"], "译文经典")
        self.assertEqual(transport.urls,
                         ["%s/papi/booklist/abcdef/get-books/1" % MIRROR])
        self.assertEqual(len(self.run_async(entry.next())), 2)
        self.assertEqual(entry.total, 6)

    def test_to_dict_is_plain_data(self):
        transport = RecordingTransport([BOOKLIST_BOOKS_JSON])
        entry = dom.BooklistItem(MIRROR, transport=transport)
        entry["url"] = "%s/booklist/9001/abcdef/slug.html" % MIRROR
        entry["name"] = "译文经典"
        self.run_async(entry.fetch())
        self.run_async(entry.next())

        blob = json.loads(json.dumps(entry.to_dict()))
        self.assertEqual(blob["name"], "译文经典")
        self.assertEqual(len(blob["items"]), 2)

    def test_fetch_without_transport_raises(self):
        entry = dom.BooklistItem(MIRROR)
        entry["url"] = "%s/booklist/1/a/b.html" % MIRROR
        with self.assertRaises(ParseFailed):
            self.run_async(entry.fetch())


if __name__ == "__main__":
    unittest.main()
