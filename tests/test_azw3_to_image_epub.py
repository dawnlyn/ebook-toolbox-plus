import struct
import unittest
import zipfile
import tempfile
from pathlib import Path

import azw3_to_image_epub as tool
from zlibrary_async_const import MAX_TITLE_CHARS, book_filename


STUB_COUNT = 6
IMAGE_FIRST = 1 + STUB_COUNT + 2  # rec0、文本桩、FLIS/FCIS 之后才是页图


def jpeg(size: int, marker: int = 1) -> bytes:
    """A minimal but recognizable JPEG payload of the requested length."""
    body = bytes([(marker + i) % 251 for i in range(max(0, size - 6))])
    return b"\xff\xd8\xff\xe0" + body + b"\xff\xd9"


def exth_record(kind: int, value: bytes) -> bytes:
    return struct.pack(">II", kind, len(value) + 8) + value


def palm_doc(records_count: int) -> bytes:
    """16-byte PalmDoc header: compression, reserved, records, reserved, size, encryption, reserved."""
    return struct.pack(">HHHHIHH", 17480, 0, records_count, 0, 9048064, 0, 0)


def rec0(image_first: int, *, title="", authors=(), cover=None, codepage=65001, header_len=264) -> bytes:
    palm = palm_doc(STUB_COUNT)
    mobi = bytearray(header_len)
    mobi[0:4] = b"MOBI"
    fields = {
        4: header_len,
        8: 2,
        12: codepage,
        88: 8,
        92: image_first,
        96: 0,
        100: 0,
        112: 0x50,
        152: 0xFFFFFFFF,
    }
    for offset, value in fields.items():
        if offset + 4 <= header_len:
            struct.pack_into(">I", mobi, offset, value)

    records = []
    if title:
        records.append(exth_record(tool.EXTH_TITLE, title.encode("utf-8")))
    for author in authors:
        records.append(exth_record(tool.EXTH_AUTHOR, author.encode("utf-8")))
    if cover is not None:
        records.append(exth_record(tool.EXTH_COVER, struct.pack(">I", cover)))
    body = b"".join(records)
    block = b"EXTH" + struct.pack(">II", len(body) + 12, len(records)) + body
    return palm + bytes(mobi) + block


def build_pdb(records, *, name="Book", pdb_type=b"BOOK", creator=b"MOBI") -> bytes:
    count = len(records)
    head = bytearray(b"\x00" * 78)
    head[0:32] = name.encode("utf-8")[:32].ljust(32, b"\x00")
    head[60:64] = pdb_type
    head[64:68] = creator
    struct.pack_into(">H", head, 76, count)

    table = bytearray()
    payload = bytearray()
    for record in records:
        table += struct.pack(">I", 78 + 8 * count + len(payload)) + b"\x00" * 4
        payload += record
    return bytes(head) + bytes(table) + bytes(payload)


def image_book(*, pages=None, cover_page=None, extra=(), name="Book", title="", authors=(), **kwargs):
    """A PalmDB whose page images start at IMAGE_FIRST, preceded by text stubs and blobs."""
    pages = list(pages) if pages is not None else [jpeg(9000, 1), jpeg(8000, 7), jpeg(7000, 19)]
    records = [rec0(IMAGE_FIRST, title=title, authors=authors, cover=cover_page, **kwargs)]
    records += [b"stub-text"] * STUB_COUNT
    records += [b"FLIS\x00\x00\x00\x08", b"FCIS\x00\x00\x00\x14"]
    records += list(pages) + list(extra) + [struct.pack(">I", tool.EOF_RECORD)]
    return build_pdb(records, name=name)


class RecordsTests(unittest.TestCase):
    def test_record_offsets_split_the_file(self):
        data = build_pdb([b"abc", b"de", b""])
        self.assertEqual(tool.read_records(data), [b"abc", b"de", b""])

    def test_reversed_offsets_are_rejected(self):
        data = bytearray(build_pdb([b"abc", b"de"]))
        struct.pack_into(">I", data, 78 + 8, 1)
        with self.assertRaises(tool.NotImageBook):
            tool.read_records(bytes(data))

    def test_non_book_type_is_rejected(self):
        data = build_pdb([rec0(IMAGE_FIRST), jpeg(100)], pdb_type=b"TEXT")
        with self.assertRaises(tool.NotImageBook):
            tool.parse_mobi(data)

    def test_missing_mobi_header_is_rejected(self):
        with self.assertRaises(tool.NotImageBook):
            tool.parse_mobi(build_pdb([b"no-mobi-here", jpeg(100)]))

    def test_empty_image_range_is_rejected(self):
        with self.assertRaises(tool.NotImageBook):
            tool.parse_mobi(build_pdb([rec0(0), jpeg(100)]))


class ExthTests(unittest.TestCase):
    def test_title_authors_and_cover_come_from_exth(self):
        data = image_book(title="Birding Is My Favorite Video Game", authors=["Mosco, Rosemary"], cover_page=1)
        info, pages, cover_index = tool.parse_mobi(data)
        self.assertEqual(info["title"], "Birding Is My Favorite Video Game")
        self.assertEqual(info["authors"], ["Mosco, Rosemary"])
        self.assertEqual(len(pages), 3)
        self.assertEqual(cover_index, 1)

    def test_cr_marker_name_leaves_no_title(self):
        data = image_book(name="CR!2ZSKVT04BS5YXEHETGXA28EXZK76")
        info, _pages, _cover = tool.parse_mobi(data)
        self.assertEqual(info["title"], "")
        self.assertEqual(info["stem"], "book (Unknown)")

    def test_missing_exth_falls_back_to_the_pdb_name(self):
        records = [rec0(IMAGE_FIRST, header_len=112)] + [b"stub-text"] * STUB_COUNT
        records += [b"FLIS\x00\x00\x00\x08", b"FCIS\x00\x00\x00\x14", jpeg(500), struct.pack(">I", tool.EOF_RECORD)]
        info, pages, _cover = tool.parse_mobi(build_pdb(records, name="Solar Stories"))
        self.assertEqual(info["title"], "Solar Stories")
        self.assertEqual(len(pages), 1)

    def test_output_stem_is_title_space_author(self):
        title = "植物知道地球的奥秘：<冒号>、问号/反斜杠|与*号" 
        data = image_book(title=title, authors=["戴维, 比尔林"])
        info, _pages, _cover = tool.parse_mobi(data)
        self.assertEqual(info["stem"], book_filename(info["title"], info["authors"]))
        for forbidden in ':/\\|*?"<>':
            self.assertNotIn(forbidden, info["stem"])
        self.assertLessEqual(len(info["stem"].split(" (")[0]), MAX_TITLE_CHARS)


class ImagesTests(unittest.TestCase):
    def test_scan_stops_at_the_eof_record(self):
        pages = [jpeg(9000, 1), jpeg(8000, 2)]
        records = [rec0(1), *pages, struct.pack(">I", tool.EOF_RECORD), jpeg(9000, 3)]
        _info, found, _cover = tool.parse_mobi(build_pdb(records))
        self.assertEqual(found, pages)

    def test_metadata_blobs_are_skipped(self):
        pages = [jpeg(9000, 1), jpeg(8000, 2)]
        _info, found, _cover = tool.parse_mobi(image_book(pages=pages))
        self.assertEqual(found, pages)

    def test_thumbnails_relative_to_the_biggest_page_are_dropped(self):
        pages = [jpeg(90000, 1), jpeg(80000, 2), jpeg(1992, 3)]
        _info, found, _cover = tool.parse_mobi(image_book(pages=pages))
        self.assertEqual(found, pages[:2])

    def test_short_records_end_the_scan(self):
        pages = [jpeg(9000, 1)]
        records = [rec0(1), *pages, b"\x00\x00", jpeg(9000, 2)]
        _info, found, _cover = tool.parse_mobi(build_pdb(records))
        self.assertEqual(found, pages)

    def test_book_without_images_is_rejected(self):
        records = [rec0(1)] + [b"FLIS\x00\x00\x00\x08", struct.pack(">I", tool.EOF_RECORD)]
        with self.assertRaises(tool.NotImageBook):
            tool.parse_mobi(build_pdb(records))


class EpubTests(unittest.TestCase):
    def build(self, **kwargs):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        _info, pages, cover = tool.parse_mobi(image_book(title="封面：冒号", authors=["某人"], **kwargs))
        target = Path(temp.name) / "out.epub"
        count = tool.build_epub({"title": "封面：冒号", "authors": ["某人"], "language": "und"}, pages, cover, target)
        return zipfile.ZipFile(target), count, pages

    def test_mimetype_is_first_and_stored(self):
        archive, _count, _pages = self.build()
        self.addCleanup(archive.close)
        self.assertEqual(archive.namelist()[0], "mimetype")
        self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
        self.assertEqual(archive.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)

    def test_every_page_gets_its_own_document(self):
        archive, count, pages = self.build()
        self.addCleanup(archive.close)
        self.assertEqual(count, len(pages))
        self.assertEqual(len([n for n in archive.namelist() if n.endswith(".xhtml")]), count + 1)
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        self.assertEqual(opf.count("<itemref"), count)
        self.assertIn('properties="nav"', opf)

    def test_images_are_copied_byte_for_byte(self):
        archive, _count, pages = self.build()
        self.addCleanup(archive.close)
        images = [n for n in archive.namelist() if n.startswith("OEBPS/images/")]
        self.assertEqual(len(images), len(pages))
        self.assertEqual(sorted(archive.read(name) for name in images), sorted(pages))

    def test_cover_moves_to_the_front_and_is_marked(self):
        archive, _count, pages = self.build(cover_page=1)
        self.addCleanup(archive.close)
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        self.assertEqual(opf.count('properties="cover-image"'), 1)
        self.assertEqual(archive.read("OEBPS/images/page-0001.jpg"), pages[1])

    def test_pages_scale_instead_of_pinning_a_box(self):
        archive, _count, _pages = self.build()
        self.addCleanup(archive.close)
        css = archive.read("OEBPS/style.css").decode("utf-8")
        page = archive.read("OEBPS/page-0001.xhtml").decode("utf-8")
        self.assertIn("max-width:100%", css)
        self.assertNotIn("position:absolute", css)
        self.assertNotIn("width=", page.split("<body>")[1])
        self.assertIn('<meta charset="utf-8"/>', page)

    def test_language_is_undetermined(self):
        archive, _count, _pages = self.build()
        self.addCleanup(archive.close)
        self.assertIn("<dc:language>und</dc:language>", archive.read("OEBPS/content.opf").decode("utf-8"))

    def test_nav_lists_every_page(self):
        archive, count, _pages = self.build()
        self.addCleanup(archive.close)
        nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
        self.assertEqual(nav.count("<li>"), count)
        self.assertIn('epub:type="toc"', nav)


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "Birding.azw3"
        self.source.write_bytes(image_book(title="Birding Is My Favorite Video Game", authors=["Mosco, Rosemary"]))

    def test_output_is_named_title_space_author(self):
        target = tool.convert_file(self.source)
        self.assertEqual(target.name, "Birding Is My Favorite Video Game (Mosco, Rosemary).epub")
        self.assertEqual(target.parent, self.root)

    def test_source_is_untouched(self):
        before = self.source.read_bytes()
        tool.convert_file(self.source)
        self.assertEqual(self.source.read_bytes(), before)

    def test_existing_output_is_not_overwritten(self):
        tool.convert_file(self.source)
        with self.assertRaises(FileExistsError):
            tool.convert_file(self.source)
        self.assertTrue(tool.convert_file(self.source, overwrite=True).exists())

    def test_directory_run_reports_converted_and_skipped(self):
        (self.root / "broken.azw3").write_bytes(b"not a pdb at all")
        (self.root / "notes.txt").write_text("ignored")
        lines = []
        summary = tool.convert_directory(self.root, log_lines=lines)
        self.assertEqual(summary["converted"], 1)
        self.assertEqual(summary["skipped"], 1)
        self.assertEqual(summary["failed"], 0)
        self.assertTrue(any("broken.azw3" in line for line in lines))

    def test_recursive_scan_reaches_nested_books(self):
        nested = self.root / "sub"
        nested.mkdir()
        (nested / "inner.mobi").write_bytes(image_book(title="Inner", authors=["X"]))
        summary = tool.convert_directory(self.root, recursive=True, log_lines=[])
        self.assertEqual(summary["converted"], 2)


class CliTests(unittest.TestCase):
    def test_parser_defaults_to_a_directory_scan(self):
        args = tool.build_parser().parse_args([])
        self.assertEqual(args.target_dirs, tool.DEFAULT_TARGET_DIRS)
        self.assertFalse(args.recursive)

    def test_missing_directory_is_reported_without_raising(self):
        tool.azw3_to_image_epubs(target_dirs=[Path(tempfile.gettempdir()) / "definitely-absent-dir"])


if __name__ == "__main__":
    unittest.main()
