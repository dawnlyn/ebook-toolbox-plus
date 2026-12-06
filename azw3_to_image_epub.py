"""把整页图片型的 AZW3/MOBI 重建成图片版 EPUB。

Kindle 的 AZW3（KF8）扫描书有两处会让普通阅读器读不出：文本记录用 HUFF/CDIC 压缩，
而解码器在这些记录上判定为递归环，全部失败；真正的书页只以 JPEG 记录的形式存在。
SumatraPDF 3.6.1 在文本记录失败后直接放弃，所以整本书打不开——图片本身是完好的。

本脚本按 PalmDB 记录表取出 `imageFirstRec` 之后的整页图片，生成一个每页一图的
EPUB 3（含封面、目录与样式），文件名遵循 `标题 (作者)`，写到源文件同目录，
不改动源文件。
"""

import argparse
import re
import struct
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from zlibrary_async_const import book_filename

PDB_HEADER_LEN = 78
PDB_RECORD_HEADER_LEN = 8
PDB_NUM_RECORDS_OFF = 76
PDB_TYPE_OFF = 60
PALMDOC_HEADER_LEN = 16
MOBI_ID_OFF = 0
MOBI_HEADER_LEN_OFF = 4
MOBI_IMAGE_FIRST_REC_OFF = 92
EXTH_ID_OFF = 0
EXTH_RECORDS_OFF = 12
EOF_RECORD = 0xE98E0D0A
CR_MARKER = "CR!"
CR_ID_LEN = 28
NON_IMAGE_TAGS = (b"FLIS", b"FCIS", b"FDST", b"DATP", b"SRCS", b"VIDE", b"RESC")
THUMBNAIL_DIVISOR = 8

EXTH_TITLE = 503
EXTH_AUTHOR = 100
EXTH_COVER = 201

IMAGE_EXTENSIONS = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png", b"GIF87a": ".gif", b"GIF89a": ".gif"}
MEDIA_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".gif": "image/gif"}
BOOK_SUFFIXES = (".azw3", ".mobi", ".prc")
DEFAULT_TARGET_DIRS = [Path(r"K:\Downloads")]
LOG_FILENAME = "azw3_image_epub_log.log"

FIXED_BOX_CSS = (
    "@charset \"utf-8\";\n"
    "html,body{margin:0;padding:0;background:#fff;}\n"
    "body{display:flex;align-items:center;justify-content:center;min-height:100%;}\n"
    "img{display:block;max-width:100%;width:auto;height:auto;margin:0 auto;}\n"
)
PAGE_TEMPLATE = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<!DOCTYPE html>\n'
    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">\n'
    '<head><title>{title}</title>'
    '<meta charset="utf-8"/>'
    '<link rel="stylesheet" type="text/css" href="style.css"/>\n'
    "</head>\n"
    '<body><img src="{src}" alt="{alt}"/></body>\n'
    "</html>\n"
)
CONTAINER_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
    '  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>\n'
    "</container>\n"
)


class NotImageBook(Exception):
    """Raised when a file is not a PalmDB MOBI, or holds no usable page images."""


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def read_records(data: bytes) -> list[bytes]:
    """Split a PalmDB container into its records, mirroring the offsets table."""
    if len(data) < PDB_HEADER_LEN:
        raise NotImageBook("文件太小，不是 PalmDB 容器")
    count = _u16(data, PDB_NUM_RECORDS_OFF)
    if count == 0 or PDB_HEADER_LEN + count * PDB_RECORD_HEADER_LEN > len(data):
        raise NotImageBook("记录表损坏或为空")

    starts = [_u32(data, PDB_HEADER_LEN + i * PDB_RECORD_HEADER_LEN) for i in range(count)]
    starts.append(len(data))
    if any(starts[i] > starts[i + 1] for i in range(count)):
        raise NotImageBook("记录偏移重叠")
    return [data[starts[i] : starts[i + 1]] for i in range(count)]


def _text(data: bytes, codepage: int) -> str:
    try:
        return data.decode("utf-8" if codepage == 65001 else "cp1252", errors="replace").strip()
    except LookupError:
        return data.decode("utf-8", errors="replace").strip()


def read_exth(rec0: bytes, header_len: int, codepage: int) -> dict:
    """Collect the EXTH fields the rebuilt book needs: title, authors, cover offset."""
    block = rec0[PALMDOC_HEADER_LEN + header_len :]
    info = {"title": "", "authors": []}
    if len(block) < EXTH_RECORDS_OFF or block[EXTH_ID_OFF:EXTH_ID_OFF + 4] != b"EXTH":
        return info

    count = _u32(block, 8)
    cursor = EXTH_RECORDS_OFF
    for _ in range(count):
        if cursor + 8 > len(block):
            break
        kind = _u32(block, cursor)
        size = _u32(block, cursor + 4)
        if size < 8:
            break
        value = block[cursor + 8 : cursor + size]
        if kind == EXTH_TITLE:
            info["title"] = _text(value, codepage)
        elif kind == EXTH_AUTHOR:
            name = _text(value, codepage)
            if name:
                info["authors"].append(name)
        elif kind == EXTH_COVER and len(value) == 4:
            info["cover"] = _u32(value, 0)
        cursor += size
    return info


def image_extension(rec: bytes) -> str:
    for magic, suffix in IMAGE_EXTENSIONS.items():
        if rec.startswith(magic):
            return suffix
    return ""


def collect_page_images(records: list[bytes], image_first: int) -> list[bytes]:
    """Take the whole-page images after ``image_first``, dropping metadata blobs."""
    pages = []
    for rec in records[image_first:]:
        if len(rec) < 4 or (len(rec) == 4 and _u32(rec, 0) == EOF_RECORD):
            break
        if rec[:4] in NON_IMAGE_TAGS:
            continue
        if not image_extension(rec):
            continue
        pages.append(rec)

    if not pages:
        raise NotImageBook("没有可用的整页图片记录")
    # 与阅读器同样的做法：远小于最大页的多是缩略图，混进正文会打乱页序
    biggest = max(len(rec) for rec in pages)
    kept = [rec for rec in pages if len(rec) >= biggest // THUMBNAIL_DIVISOR]
    return kept or pages


def parse_mobi(data: bytes) -> tuple[dict, list[bytes], int | None]:
    """Return ``(info, page_images, cover_index)`` for an image-only MOBI/AZW3 payload."""
    records = read_records(data)
    if data[PDB_TYPE_OFF:PDB_TYPE_OFF + 4] != b"BOOK":
        raise NotImageBook("不是 BOOK 类型的 PalmDB 文件")

    rec0 = records[0] if records else b""
    if len(rec0) < PALMDOC_HEADER_LEN + 16 or rec0[PALMDOC_HEADER_LEN + MOBI_ID_OFF :][:4] != b"MOBI":
        raise NotImageBook("缺少 MOBI 头")

    header_len = _u32(rec0, PALMDOC_HEADER_LEN + MOBI_HEADER_LEN_OFF)
    if header_len < MOBI_IMAGE_FIRST_REC_OFF + 4:
        raise NotImageBook("MOBI 头过短，没有图片记录位置")
    image_first = _u32(rec0, PALMDOC_HEADER_LEN + MOBI_IMAGE_FIRST_REC_OFF)
    if image_first <= 0 or image_first >= len(records):
        raise NotImageBook("没有图片记录区间")

    codepage = _u32(rec0, PALMDOC_HEADER_LEN + 12)
    info = read_exth(rec0, header_len, codepage)
    if not info["title"]:
        info["title"] = _pdb_name(data)
    # 容器里没有可信的语种字段，按 ISO 639-2 的 undetermined 填写
    info["language"] = "und"
    info["stem"] = book_filename(info["title"], info["authors"])

    pages = collect_page_images(records, image_first)
    cover_index = None
    # EXTH 201 存的是相对 imageFirstRec 的 1 基序号，即记录号 = imageFirstRec + offset
    offset = info.get("cover")
    if offset:
        record_no = image_first + offset
        if record_no < len(records):
            candidate = records[record_no]
            if candidate in pages:
                cover_index = pages.index(candidate)
    return info, pages, cover_index


def _pdb_name(data: bytes) -> str:
    """The 32-byte PalmDB name, minus the ``CR!`` marker plus 28-char id DRM removal leaves."""
    raw = data[:32].split(b"\x00")[0].decode("utf-8", errors="replace").strip()
    if raw.startswith(CR_MARKER):
        raw = raw[len(CR_MARKER) + CR_ID_LEN :].strip()
    return re.sub(r"\s+", " ", raw)


def _write(writer: zipfile.ZipFile, name: str, payload: bytes, *, stored: bool = False) -> None:
    info = zipfile.ZipInfo(name, date_time=datetime.now().timetuple()[:6])
    info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    writer.writestr(info, payload)


def build_epub(info: dict, pages: list[bytes], cover_index: int | None, target: Path) -> int:
    """Write one page per image plus a cover page and a TOC; returns the page count."""
    order = list(range(len(pages)))
    if cover_index is not None:
        order.remove(cover_index)
        order.insert(0, cover_index)

    entries = []
    for number, index in enumerate(order, start=1):
        suffix = image_extension(pages[index])
        entries.append(
            {
                "number": number,
                "index": index,
                "image": f"page-{number:04d}{suffix}",
                "id": f"page-{number:04d}",
                "media": MEDIA_TYPES[suffix],
                "is_cover": cover_index is not None and index == cover_index,
            }
        )

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="style" href="style.css" media-type="text/css"/>',
    ]
    spine_items = []
    for entry in entries:
        cover_prop = ' properties="cover-image"' if entry["is_cover"] else ""
        manifest_items.append(
            f'    <item id="img-{entry["id"]}" href="images/{entry["image"]}" '
            f'media-type="{entry["media"]}"{cover_prop}/>'
        )
        manifest_items.append(
            f'    <item id="{entry["id"]}" href="{entry["id"]}.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine_items.append(f'    <itemref idref="{entry["id"]}"/>')

    title = escape(info["title"] or "Scanned book")
    creator = escape(info["authors"][0]) if info["authors"] else ""
    modified = datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    language = escape(info["language"])
    identifier = f"urn:uuid:{uuid.uuid4()}"

    opf = "\n".join(
        [
            '<?xml version="1.0" encoding="utf-8"?>',
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">',
            '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">',
            f"    <dc:identifier id=\"bookid\">{identifier}</dc:identifier>",
            f"    <dc:title>{title}</dc:title>",
            f"    <dc:language>{language}</dc:language>",
            f"    <meta property=\"dcterms:modified\">{modified}</meta>",
        ]
        + ([f"    <dc:creator>{creator}</dc:creator>"] if creator else [])
        + [
            "  </metadata>",
            "  <manifest>",
            *manifest_items,
            "  </manifest>",
            "  <spine>",
            *spine_items,
            "  </spine>",
            "</package>",
        ]
    )

    nav_entries = "".join(f'<li><a href="{entry["id"]}.xhtml">第 {entry["number"]} 页</a></li>' for entry in entries)
    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{language}" lang="{language}">\n<head><title>{title}</title></head>\n'
        f'<body><nav epub:type="toc" id="toc"><h1>{title}</h1><ol>{nav_entries}</ol></nav></body>\n</html>\n'
    )

    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as writer:
        # EPUB 容器规则：mimetype 必须是第一个条目且不压缩
        _write(writer, "mimetype", b"application/epub+zip", stored=True)
        _write(writer, "META-INF/container.xml", CONTAINER_XML.encode("utf-8"))
        _write(writer, "OEBPS/content.opf", opf.encode("utf-8"))
        _write(writer, "OEBPS/nav.xhtml", nav.encode("utf-8"))
        _write(writer, "OEBPS/style.css", FIXED_BOX_CSS.encode("utf-8"))
        for entry in entries:
            _write(writer, f"OEBPS/images/{entry['image']}", pages[entry["index"]])
            page = PAGE_TEMPLATE.format(
                lang=language,
                title=f"{title} — {entry['number']}",
                src=f"images/{entry['image']}",
                alt=str(entry["number"]),
            )
            _write(writer, f"OEBPS/{entry['id']}.xhtml", page.encode("utf-8"))
    return len(entries)


def convert_file(source: Path, *, overwrite: bool = False) -> Path:
    """Rebuild ``source`` into ``标题 (作者).epub`` next to it; the source is untouched."""
    info, pages, cover_index = parse_mobi(source.read_bytes())
    target = source.with_name(f"{info['stem']}.epub")
    if target.exists() and not overwrite:
        raise FileExistsError(f"输出文件已存在：{target.name}")
    build_epub(info, pages, cover_index, target)
    return target


def iter_books(target_dir: Path, recursive: bool = False):
    walk = target_dir.rglob if recursive else target_dir.glob
    for pattern in BOOK_SUFFIXES:
        for path in sorted(walk("*" + pattern)):
            yield path


def convert_directory(target_dir: Path, recursive: bool = False, log_lines=None) -> dict:
    """Convert every image-only AZW3/MOBI in a directory; unusable ones are reported and skipped."""
    log_lines = log_lines if log_lines is not None else []
    summary = {"converted": 0, "skipped": 0, "failed": 0}

    for path in iter_books(target_dir, recursive):
        try:
            target = convert_file(path)
        except FileExistsError as exc:
            summary["skipped"] += 1
            log_lines.append(str(exc))
        except NotImageBook as exc:
            summary["skipped"] += 1
            log_lines.append(f"跳过 {path.name}：{exc}")
        except Exception as exc:
            summary["failed"] += 1
            message = f"处理 {path.name} 时出错: {exc}"
            log_lines.append(message)
            print(message)
        else:
            summary["converted"] += 1
            log_lines.append(f"已输出 {target.name}")
            print(f"已输出 {target.name}")

    return summary


def build_parser():
    parser = argparse.ArgumentParser(description="把整页图片型的 AZW3/MOBI 重建成图片版 EPUB")
    parser.add_argument("--target-dir", dest="target_dirs", nargs="+", type=Path, default=DEFAULT_TARGET_DIRS,
                        help="要处理的目录列表")
    parser.add_argument("--recursive", action="store_true", help="连同子目录一起处理")
    return parser


def azw3_to_image_epubs(target_dirs=None, recursive=False):
    for target_dir in (target_dirs or DEFAULT_TARGET_DIRS):
        target_dir = target_dir.expanduser()
        if not target_dir.is_dir():
            print(f"错误：目录 '{target_dir}' 不存在")
            continue
        print(f"\n处理目录: {target_dir}")
        log_lines = []
        summary = convert_directory(target_dir, recursive=recursive, log_lines=log_lines)
        print(f"完成：转换 {summary['converted']}，跳过 {summary['skipped']}，失败 {summary['failed']}")

        log_file = target_dir / LOG_FILENAME
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(
                f"处理时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"处理目录: {target_dir}\n递归: {recursive}\n"
                + "\n".join(log_lines)
                + "\n\n"
            )
        print(f"日志已保存到: {log_file}")


def run_cli(argv=None):
    args = build_parser().parse_args(argv)
    azw3_to_image_epubs(target_dirs=args.target_dirs, recursive=args.recursive)


if __name__ == "__main__":
    run_cli()
