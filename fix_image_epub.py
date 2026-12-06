"""纯图片 EPUB 的版式修复工具。

Epubor Ultimate 一类工具从 Kindle（KFX/TopReader）转出的扫描书，会把每一页钉成
`img.singlePage { position:absolute; width:800px; height:1123px }` 的固定盒子，
整包里一条分页规则都没有。这套写法只在 Kindle 自己的固定视口里成立；按自身视口高度
分页的阅读器（如 SumatraPDF）会把一整页图切成跨页的两半，并且图不会随窗口缩放。

本脚本向每个命中的样式表追加覆盖规则，并去掉 HTML 上与真实像素不符的 width/height
属性，其余条目按原字节复制。输出写到同目录的新文件（默认后缀 `.fixed.epub`），
原文件不改动。
"""

import argparse
import re
import zipfile
from datetime import datetime
from pathlib import Path

DEFAULT_TARGET_DIRS = [Path(r'K:\Downloads')]
OUTPUT_SUFFIX = '.fixed.epub'
LOG_FILENAME = 'fix_image_epub_log.log'

OVERRIDE_MARKER = 'image-fit override'
OVERRIDE_CSS = (
    "\n/* %s：扫描页按窗口宽度缩放，并且每页独立成页 */\n"
    "div.fs{position:static !important;width:auto !important;height:auto !important;"
    "margin:0 !important;page-break-after:always !important;}\n"
    "img.singlePage{position:static !important;display:block !important;width:100%% !important;"
    "height:auto !important;max-width:100%% !important;}\n" % OVERRIDE_MARKER
)

FIXED_BOX = re.compile(r'img\.singlePage\s*\{[^}]*width:\s*\d{3,4}px', re.I)
IMG_TAG = re.compile(r'<img\b[^>]*>', re.I)
SIZE_ATTR = re.compile(r'\s+(?:width|height)\s*=\s*"[^"]*"', re.I)

CSS_SUFFIXES = ('.css',)
HTML_SUFFIXES = ('.html', '.xhtml', '.htm')


def _decode(data: bytes):
    """Return the text only when it round-trips as UTF-8, so oddball encodings stay untouched."""
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return None
    return text if text.encode('utf-8') == data else None


def is_fixed_box_image_epub(reader: zipfile.ZipFile) -> bool:
    """True when a stylesheet pins page images to a fixed pixel box."""
    for name in reader.namelist():
        if not name.lower().endswith(CSS_SUFFIXES):
            continue
        text = _decode(reader.read(name))
        if text and FIXED_BOX.search(text):
            return True
    return False


def strip_image_sizes(markup: str) -> str:
    """Drop the bogus width/height attributes from img tags; CSS alone decides the size."""
    return IMG_TAG.sub(lambda match: SIZE_ATTR.sub('', match.group(0)), markup)


def output_path_for(source: Path) -> Path:
    return source.with_name(f'{source.stem}{OUTPUT_SUFFIX}')


def fix_epub(source: Path, target: Path) -> int:
    """Write a patched copy of ``source`` to ``target``; returns how many entries changed."""
    patched = 0
    with zipfile.ZipFile(source) as reader, zipfile.ZipFile(target, 'w') as writer:
        for index, name in enumerate(reader.namelist()):
            info = reader.getinfo(name)
            data = reader.read(name)
            lowered = name.lower()

            # EPUB 要求 mimetype 是首个条目且不压缩，重写时保持这两点
            if index == 0 and lowered == 'mimetype':
                writer.writestr(zipfile.ZipInfo(name, date_time=info.date_time), data, compress_type=zipfile.ZIP_STORED)
                continue

            text = _decode(data)
            if text is not None:
                if lowered.endswith(CSS_SUFFIXES) and FIXED_BOX.search(text) and OVERRIDE_MARKER not in text:
                    data = (text + OVERRIDE_CSS).encode('utf-8')
                    patched += 1
                elif lowered.endswith(HTML_SUFFIXES):
                    cleaned = strip_image_sizes(text)
                    if cleaned != text:
                        data = cleaned.encode('utf-8')
                        patched += 1

            writer.writestr(zipfile.ZipInfo(name, date_time=info.date_time), data, compress_type=zipfile.ZIP_DEFLATED)
    return patched


def iter_epubs(target_dir: Path, recursive: bool = False):
    walk = target_dir.rglob if recursive else target_dir.glob
    for path in sorted(walk('*.epub')):
        if path.name.lower().endswith(OUTPUT_SUFFIX):
            continue
        yield path


def fix_directory(target_dir: Path, recursive: bool = False, log_lines=None) -> dict:
    """Patch every fixed-box image epub in one directory; the originals stay untouched."""
    log_lines = log_lines if log_lines is not None else []
    summary = {'fixed': 0, 'skipped': 0, 'failed': 0}

    for epub_path in iter_epubs(target_dir, recursive):
        target = output_path_for(epub_path)
        try:
            if target.exists():
                summary['skipped'] += 1
                log_lines.append(f'输出文件已存在，跳过: {target.name}')
                continue
            with zipfile.ZipFile(epub_path) as reader:
                if not is_fixed_box_image_epub(reader):
                    summary['skipped'] += 1
                    log_lines.append(f'非固定盒子图片书，跳过: {epub_path.name}')
                    continue
                already = any(
                    OVERRIDE_MARKER in (_decode(reader.read(name)) or '')
                    for name in reader.namelist()
                    if name.lower().endswith(CSS_SUFFIXES)
                )
            if already:
                summary['skipped'] += 1
                log_lines.append(f'已修复过，跳过: {epub_path.name}')
                continue

            changed = fix_epub(epub_path, target)
            summary['fixed'] += 1
            log_lines.append(f'已输出 {target.name}（改写 {changed} 个条目）')
            print(f'已输出 {target.name}（改写 {changed} 个条目）')
        except Exception as exc:
            summary['failed'] += 1
            message = f'处理 {epub_path.name} 时出错: {exc}'
            log_lines.append(message)
            print(message)

    return summary


def build_parser():
    parser = argparse.ArgumentParser(description='修复纯图片 EPUB 的固定盒子版式，输出 .fixed.epub 新文件')
    parser.add_argument('--target-dir', dest='target_dirs', nargs='+', type=Path, default=DEFAULT_TARGET_DIRS,
                        help='要处理的目录列表')
    parser.add_argument('--recursive', action='store_true', help='连同子目录一起处理')
    return parser


def fix_image_epubs(target_dirs=None, recursive=False):
    for target_dir in (target_dirs or DEFAULT_TARGET_DIRS):
        target_dir = target_dir.expanduser()
        if not target_dir.is_dir():
            print(f"错误：目录 '{target_dir}' 不存在")
            continue
        print(f'\n处理目录: {target_dir}')
        log_lines = []
        summary = fix_directory(target_dir, recursive=recursive, log_lines=log_lines)
        print(f"完成：修复 {summary['fixed']}，跳过 {summary['skipped']}，失败 {summary['failed']}")

        log_file = target_dir / LOG_FILENAME
        with log_file.open('a', encoding='utf-8') as handle:
            handle.write(
                f"处理时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"处理目录: {target_dir}\n递归: {recursive}\n"
                + '\n'.join(log_lines)
                + '\n\n'
            )
        print(f'日志已保存到: {log_file}')


def run_cli(argv=None):
    args = build_parser().parse_args(argv)
    fix_image_epubs(target_dirs=args.target_dirs, recursive=args.recursive)


if __name__ == '__main__':
    run_cli()
