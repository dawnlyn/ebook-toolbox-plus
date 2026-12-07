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
  </div>
  <div class="book-rating">4 . 2 / 5</div>
</div>
<a class="btn btn-primary dlButton reader-link" href="https://reader.z-library.sk/read/xyz">Read Online</a>
<a class="btn btn-default dlButton addDownloadedBook" href="/dl/abc123">epub , 1.2 MB</a>
</body></html>"""

DETAIL_UNAVAILABLE_HTML = DETAIL_HTML.replace('>epub , 1.2 MB</a>', '>unavailable</a>')

# 未分类的书页在同一个盒子里渲染整站“添加分类”选择器，选项链接不是本书的分类。
DETAIL_NO_CATEGORY_HTML = """<html><body>
<div class="row cardBooks">
  <z-cover title="局外人" id="444"><img class="image" src="https://covers.example/444.jpg"></z-cover>
  <div class="col-sm-9"><a href="/authors/1/albert-camus">Albert Camus</a></div>
  <div class="bookDetailsBox">
    <div class="property_categories"><div class="property_label">Categories:</div><div class="property_value">
      <span class="no-category-wrap">
        <li class="searchResultFilter categoriesFilter">
          <button class="categoriesFilter__button" type="button">
            <span class="categoriesFilter__buttonLabel" data-placeholder="Add a category"></span>
          </button>
          <ul class="categoriesFilter__list">
            <li><a href="/category/43/Arts-Photography">Arts - Photography</a></li>
            <li><a href="/category/265/Fiction-Classics">Fiction - Classics</a></li>
            <li><a href="/category/575/Science-Fiction-High-Tech">Science Fiction</a></li>
          </ul>
        </li>
      </span>
    </div></div>
  </div>
</div>
<a class="btn btn-default dlButton addDownloadedBook" href="/dl/zzz">epub , 900 KB</a>
</body></html>"""

DETAIL_MIXED_CATEGORY_HTML = DETAIL_NO_CATEGORY_HTML.replace(
    '<span class="no-category-wrap">',
    '<a href="/category/273/Fiction-Literary-Fiction">Fiction - Literary Fiction</a>'
    '<a href="/category/265/Fiction-Classics">Fiction - Classics</a>'
    '<span class="no-category-wrap">',
)

# 与站点真实书页同构：分类带链接、语言的值是 span、IPFS 是两个复制图标、
# ISBN 行靠额外的 class 与标签区分 10/13，property_language_year 只是重复输出。
DETAIL_FULL_HTML = """<html><body>
<div class="row cardBooks">
  <z-cover title="活着" id="555"><img class="image" src="https://covers.example/555.jpg"></z-cover>
  <div class="col-sm-9"><a href="/authors/9/yu-hua">余华</a></div>
  <div id="bookDescriptionBox">一个关于活着的故事。</div>
  <div class="bookDetailsBox">
    <div class="bookProperty property_categories"><div class="property_label">Categories:</div>
      <div class="property_value"><a href="/category/273/Fiction-Literary-Fiction">Fiction - Literary Fiction</a></div></div>
    <div class="bookProperty property_content_type"><div class="property_label">Content Type:</div><div class="property_value">Books</div></div>
    <div class="bookProperty property_year"><div class="property_label">Year:</div><div class="property_value">2012</div></div>
    <div class="bookProperty property_edition"><div class="property_label">Edition:</div><div class="property_value">3rd</div></div>
    <div class="bookProperty property_publisher"><div class="property_label">Publisher:</div><div class="property_value">作家出版社</div></div>
    <div class="bookProperty property_language"><div class="property_label">Language:</div><span class="property_value text-capitalize">Chinese</span></div>
    <div class="bookProperty property_pages"><div class="property_label">Pages:</div><div class="property_value"><span title="Pages paperback">208</span></div></div>
    <div class="bookProperty property_isbn 10"><div class="property_label">ISBN 10:</div><div class="property_value">750636543X</div></div>
    <div class="bookProperty property_isbn 13"><div class="property_label">ISBN 13:</div><div class="property_value">9787506365437</div></div>
    <div class="bookProperty property_series"><div class="property_label">Series:</div><div class="property_value">二十世纪中文小说经典</div></div>
    <div class="bookProperty property_file"><div class="property_label">File:</div><div class="property_value">EPUB, 168 KB</div></div>
    <div class="bookProperty property_ipfs_cid"><div class="property_label">IPFS:</div><div class="property_value">
      <span class="z-copy-icon tooltip-init" data-copy="QmfV1rbJpFuz1mtjSj2c5LtfQJJr7vZQodALhpZAm5pg9D" title="Copy">CID</span> ,
      <span class="z-copy-icon tooltip-init" data-copy="bafk2bzacedcvbw2w4lrzjygz4pjapbnu6al5jfamfzhcndtad7opxurw6kxiy" title="Copy">CID Blake2b</span>
    </div></div>
    <div class="bookProperty property_language_year">chinese, 2012</div>
  </div>
</div>
<a class="btn btn-default dlButton addDownloadedBook" href="/dl/hhh">epub , 168 KB</a>
</body></html>"""

LIMITS_HTML = """<html><body><div class="dstats-info">
<div class="d-count">20/999</div><div class="d-reset">2 hours 5 minutes</div>
</div></body></html>"""
LIMITS_NO_COUNT_HTML = "<html><body><div class='dstats-info'>x</div></body></html>"
LIMITS_EMPTY_HTML = "<html><body><div class='other'>x</div></body></html>"

HISTORY_HTML = """<html><body><div class="dstats-content"><table>
<tr class="dstats-row" data-item_id="25019004"><td><div class="book-title"><a href="/book/aaa/x.html">局外人</a></div></td>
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
    def test_reader_shortcut_is_not_treated_as_download(self):
        parsed = dom.parse_book_detail(DETAIL_HTML, MIRROR, "/book/111/slug.html")

        self.assertEqual(parsed["download_url"], "%s/dl/abc123" % MIRROR)
        self.assertNotIn("reader.z-library.sk", parsed["download_url"])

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
        self.assertEqual(parsed["extension"], "epub")
        self.assertEqual(parsed["size"], "1.2 MB")
        self.assertEqual(parsed["rating"], "4.2/5")
        self.assertEqual(parsed["download_url"], "%s/dl/abc123" % MIRROR)
        self.assertEqual(parsed["authors"][0]["author"], "Albert Camus")
        self.assertEqual(parsed["authors"][1]["author_url"], "%s/authors/2/rogue" % MIRROR)
        self.assertEqual(len(parsed["authors"]), 2)

    def test_uncategorised_book_keeps_the_picker_out_of_categories(self):
        parsed = dom.parse_book_detail(DETAIL_NO_CATEGORY_HTML, MIRROR, "/book/444/x.html")

        self.assertEqual(parsed["name"], "局外人")
        self.assertEqual(parsed["download_url"], "%s/dl/zzz" % MIRROR)
        self.assertNotIn("categories", parsed)
        self.assertNotIn("categories_url", parsed)

    def test_only_the_book_own_categories_are_read(self):
        parsed = dom.parse_book_detail(DETAIL_MIXED_CATEGORY_HTML, MIRROR, "/book/444/x.html")

        self.assertEqual(parsed["name"], "局外人")
        self.assertEqual(parsed["categories"], "Fiction - Literary Fiction / Fiction - Classics")
        self.assertEqual(parsed["categories_url"], "%s/category/273/Fiction-Literary-Fiction" % MIRROR)
        self.assertNotIn("Arts - Photography", parsed["categories"])
        self.assertNotIn("Science Fiction", parsed["categories"])

    def test_detail_reads_every_property_row_of_the_page(self):
        parsed = dom.parse_book_detail(DETAIL_FULL_HTML, MIRROR, "/book/555/x.html")

        self.assertEqual(parsed["name"], "活着")
        self.assertEqual(parsed["content_type"], "Books")
        self.assertEqual(parsed["year"], "2012")
        self.assertEqual(parsed["edition"], "3rd")
        self.assertEqual(parsed["publisher"], "作家出版社")
        self.assertEqual(parsed["language"], "Chinese")
        self.assertEqual(parsed["pages"], "208")
        self.assertEqual(parsed["series"], "二十世纪中文小说经典")
        self.assertEqual(parsed["categories"], "Fiction - Literary Fiction")
        self.assertEqual(parsed["ISBN 10"], "750636543X")
        self.assertEqual(parsed["ISBN 13"], "9787506365437")
        self.assertEqual(parsed["extension"], "epub")
        self.assertEqual(parsed["size"], "168 KB")
        self.assertEqual(parsed["ipfs_cid"], "QmfV1rbJpFuz1mtjSj2c5LtfQJJr7vZQodALhpZAm5pg9D")
        self.assertEqual(parsed["ipfs_cid_blake2b"], "bafk2bzacedcvbw2w4lrzjygz4pjapbnu6al5jfamfzhcndtad7opxurw6kxiy")
        self.assertNotIn("language_year", parsed)
        self.assertNotIn("file", parsed)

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
        self.assertEqual(rows[0]["download_url"], "%s/dl/aaa" % MIRROR)
        # 行上的 data-item_id 是站点的数字书号，入队时要一并记住
        self.assertEqual(rows[0]["id"], "25019004")
        self.assertEqual(rows[1]["date"], "01.12.2026")
        self.assertNotIn("time", rows[1])
        self.assertNotIn("id", rows[1])
        self.assertEqual(rows[1]["url"], "%s/book/bbb/y.html" % MIRROR)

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


if __name__ == "__main__":
    unittest.main()
