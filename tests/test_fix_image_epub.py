import hashlib
import unittest
import zipfile
import tempfile
from pathlib import Path

import fix_image_epub as fixer


PAGE_HTML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
    '<link href="flow.css" rel="stylesheet" type="text/css"/></head>'
    '<body><div class="fs"><div><img class="singlePage" src="Image00001.jpg" '
    'width="1457" height="2048"/></div></div><table width="800"><tr><td>x</td></tr></table></body></html>'
)
PAGE_CSS = "img.singlePage {width: 800px;height: 1123px; }\ndiv.fs {width: 800px;height: 1124px;}\n"

TEXT_HTML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<html xmlns="http://www.w3.org/1999/xhtml"><head><link href="text.css" rel="stylesheet"/></head>'
    '<body><p>正文若干</p></body></html>'
)
TEXT_CSS = "p { text-indent: 1em; }\n"

OPF = '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf"><metadata/><manifest/><spine/></package>'
CONTAINER = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"/></container>'


def build_epub(path: Path, html=PAGE_HTML, css=PAGE_CSS, css_name='OEBPS/flow.css'):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(zipfile.ZipInfo('mimetype'), 'application/epub+zip')
        archive.writestr(zipfile.ZipInfo('META-INF/container.xml'), CONTAINER)
        archive.writestr(zipfile.ZipInfo('OEBPS/content.opf'), OPF)
        archive.writestr(zipfile.ZipInfo('OEBPS/text00001.html'), html)
        archive.writestr(zipfile.ZipInfo(css_name), css)


def read(archive: zipfile.ZipFile, name: str) -> str:
    return archive.read(name).decode('utf-8')


class DetectTests(unittest.TestCase):
    def test_fixed_box_stylesheet_is_detected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'scan.epub'
            build_epub(path)
            with zipfile.ZipFile(path) as archive:
                self.assertTrue(fixer.is_fixed_box_image_epub(archive))

    def test_ordinary_text_epub_is_not_detected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'text.epub'
            build_epub(path, html=TEXT_HTML, css=TEXT_CSS)
            with zipfile.ZipFile(path) as archive:
                self.assertFalse(fixer.is_fixed_box_image_epub(archive))


class StripAttributeTests(unittest.TestCase):
    def test_only_img_attributes_are_removed(self):
        cleaned = fixer.strip_image_sizes(PAGE_HTML)

        self.assertNotIn('width="1457"', cleaned)
        self.assertNotIn('height="2048"', cleaned)
        self.assertIn('<img class="singlePage" src="Image00001.jpg"/>', cleaned)
        # 表格上的 width 不属于图片，必须原样保留
        self.assertIn('<table width="800">', cleaned)


class FixTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)

    def tearDown(self):
        self._temp.cleanup()

    def test_patched_copy_keeps_container_layout_and_adds_the_override(self):
        source = self.root / 'scan.epub'
        build_epub(source)
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        target = fixer.output_path_for(source)

        changed = fixer.fix_epub(source, target)

        self.assertGreaterEqual(changed, 2)
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            self.assertEqual(names[0], 'mimetype')
            self.assertEqual(archive.getinfo('mimetype').compress_type, zipfile.ZIP_STORED)
            self.assertEqual(len(names), 5)
            css = read(archive, 'OEBPS/flow.css')
            self.assertIn(fixer.OVERRIDE_MARKER, css)
            self.assertIn('img.singlePage{position:static !important', css)
            self.assertIn('page-break-after:always', css)
            # 原规则保留，覆盖规则追加在后面
            self.assertIn('img.singlePage {width: 800px;height: 1123px; }', css)
            html = read(archive, 'OEBPS/text00001.html')
            self.assertNotIn('width="1457"', html)
            self.assertIn('<table width="800">', html)
            self.assertEqual(read(archive, 'OEBPS/content.opf'), OPF)

        # 原文件一个字节都没动
        self.assertEqual(before, hashlib.sha256(source.read_bytes()).hexdigest())

    def test_patching_an_already_patched_file_adds_the_override_once(self):
        source = self.root / 'scan.epub'
        build_epub(source)
        first = fixer.output_path_for(source)
        fixer.fix_epub(source, first)

        second = self.root / 'again.epub'
        fixer.fix_epub(first, second)

        with zipfile.ZipFile(second) as archive:
            self.assertEqual(len(archive.namelist()), 5)
            self.assertEqual(read(archive, 'OEBPS/flow.css').count(fixer.OVERRIDE_MARKER), 1)
            self.assertIsNone(archive.testzip())

    def test_directory_run_writes_new_files_and_skips_text_books(self):
        build_epub(self.root / 'scan.epub')
        build_epub(self.root / 'text.epub', html=TEXT_HTML, css=TEXT_CSS)

        summary = fixer.fix_directory(self.root)

        self.assertEqual(summary, {'fixed': 1, 'skipped': 1, 'failed': 0})
        self.assertTrue((self.root / 'scan.fixed.epub').exists())
        self.assertFalse((self.root / 'text.fixed.epub').exists())

    def test_rerunning_the_directory_skips_generated_files(self):
        build_epub(self.root / 'scan.epub')

        first = fixer.fix_directory(self.root)
        second = fixer.fix_directory(self.root)

        self.assertEqual(first['fixed'], 1)
        self.assertEqual(second, {'fixed': 0, 'skipped': 1, 'failed': 0})
        self.assertEqual(len(list(self.root.glob('*.epub'))), 2)

    def test_recursive_walk_reaches_subdirectories(self):
        nested = self.root / 'a' / 'b'
        nested.mkdir(parents=True)
        build_epub(nested / 'scan.epub')

        flat = fixer.fix_directory(self.root)
        deep = fixer.fix_directory(self.root, recursive=True)

        self.assertEqual(flat['fixed'], 0)
        self.assertEqual(deep['fixed'], 1)
        self.assertTrue((nested / 'scan.fixed.epub').exists())

    def test_broken_archive_is_reported_as_failed(self):
        (self.root / 'broken.epub').write_bytes(b'not a zip at all')

        summary = fixer.fix_directory(self.root)

        self.assertEqual(summary, {'fixed': 0, 'skipped': 0, 'failed': 1})


if __name__ == '__main__':
    unittest.main()
