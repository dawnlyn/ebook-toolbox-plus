"""Constants and exceptions for the asynchronous Z-Library client.

Request semantics follow the unofficial Z-Library API surface. Licensed
materials are not vendored here; this module is an independent implementation.
"""

import glob
import re
from enum import Enum
from pathlib import Path


DEFAULT_DOMAIN = "z-library.sk"
DOMAIN_CHOICES = ("z-library.sk", "z-lib.sk", "1lib.sk")

LOGIN_PATH = "/rpc.php"
EAPI_PROFILE_PATH = "/eapi/user/profile"
EAPI_DOWNLOADED_PATH = "/eapi/user/book/downloaded"
SEARCH_PATH = "/s/{query}"
FULLTEXT_PATH = "/fulltext/{query}"
BOOK_PATH = "/book/{id}"
BOOKLIST_SEARCH_PATH = "/booklists"
BOOKLIST_PRIVATE_PATH = "/booklists/my"
DOWNLOADS_PAGE_PATH = "/users/downloads"
DOWNLOAD_HISTORY_PATH = "/users/downloads"

IMPERSONATE = "chrome124"
TIMEOUT_TOTAL = 180.0
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

NO_DOWNLOADS_TEXT = "Downloads not found"
NO_BOOKLISTS_TEXT = "On your request nothing has been found"

MIME_EXTENSIONS = {
    "application/epub+zip": ".epub",
    "application/pdf": ".pdf",
    "application/x-mobipocket-ebook": ".mobi",
    "application/vnd.amazon.ebook": ".azw3",
    "application/x-azw3": ".azw3",
    "application/x-fb2": ".fb2",
    "text/plain": ".txt",
    "application/rtf": ".rtf",
    "application/x-djvu": ".djvu",
    "image/vnd.djvu": ".djvu",
}


def extension_for_content_type(content_type: str) -> str:
    """Map a response mime type to a file extension; unknown types add nothing."""
    primary = (content_type or "").split(";", 1)[0].strip().lower()
    return MIME_EXTENSIONS.get(primary, "")


MIN_COUNT = 1
MAX_COUNT = 50

# 下载文件名规则：站点自己的命名格式是 `标题 (作者)`，多作者取第一位。
WINDOWS_FORBIDDEN = '<>:"/\\|?*'
MAX_TITLE_CHARS = 64
# 站点常把全部作者与译者挤进一个 author 字段（上百字），不截断会顶爆 Windows 路径长度
MAX_AUTHOR_CHARS = 32
FALLBACK_STEM = "book"
# 站点没有作者信息时的占位符，保证每个文件都符合 `标题 (作者)` 规则。
UNKNOWN_AUTHOR = "Unknown"


def strip_forbidden(text) -> str:
    """Delete the characters Windows refuses in a name; control characters go too."""
    kept = [ch for ch in str(text or "") if ch not in WINDOWS_FORBIDDEN and ord(ch) >= 32]
    return "".join(kept).strip().rstrip(". ")


def shorten_title(title, limit: int = MAX_TITLE_CHARS) -> str:
    """Cap the title at `limit` characters (CJK counts as one) and mark the cut."""
    cleaned = strip_forbidden(title)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def first_author(authors) -> str:
    """Accept the card shapes: strings, or dicts carrying an `author` key."""
    for entry in authors or []:
        name = entry if isinstance(entry, str) else str((entry or {}).get("author") or "")
        name = strip_forbidden(name)
        if name:
            return name
    return ""


def all_authors(authors) -> list[str]:
    """按站点给的顺序取全部作者名（用于入库留存，命名仍只取第一位）。

    条目形态与 :func:`first_author` 相同：字符串，或带 ``author`` 键的字典；空值丢弃，同名重复只留一次。
    """
    out = []
    for entry in authors or []:
        name = entry if isinstance(entry, str) else str((entry or {}).get("author") or "")
        name = strip_forbidden(name)
        if name and name not in out:
            out.append(name)
    return out


# 名字末尾的作者括号：可能是上一次格式化留下的，也可能是站点标题自带的。
# 允许一层嵌套，作者本身带括号的情况很常见（``John Langan & Paul Tremblay (ed)``）。
NAME_TAIL = re.compile(r"\s*\(((?:[^()]|\([^()]*\))*)\)$")


def shorten_author(author) -> str:
    """作者限长 32 字符，超出同样以 ``…`` 收尾。

    作者只按分隔符取第一位、其余原样保留（用户定的口径），所以这一层截断是防止整条路径过长
    的唯一必要收敛，不动括号、国籍前缀这些"脏字符"。
    """
    return shorten_title(author, MAX_AUTHOR_CHARS)


def book_filename(title, authors=None) -> str:
    """拼出不带扩展名的 `标题 (作者)`。

    作者依次取自 ``authors``、名字末尾已有的括号尾缀，都没有就用 ``Unknown`` 占位。
    截断分开算：标题主体限 64 字、作者限 32 字，长书名截成 ``…`` 时作者仍然完整，
    作者过长也不会把整条路径顶爆；同一位作者不会被叠成 ``X (余华) (余华)``。
    """
    raw = strip_forbidden(title)
    match = NAME_TAIL.search(raw)
    tail = match.group(1).strip() if match else ""
    given = first_author(authors)
    # 尾缀本身就是作者（或没有别的作者来源）时剥掉它，免得叠成两段括号
    base = raw[: match.start()] if (match and (not given or given == tail)) else raw
    stem = shorten_title(base) or FALLBACK_STEM
    return "%s (%s)" % (stem, shorten_author(given or tail) or UNKNOWN_AUTHOR)


def name_taken(directory: Path, stem: str, suffix: str = "", ignore: Path | None = None, dotted: bool | None = None) -> bool:
    """目录里是否已经有这个名字。

    没给 ``suffix`` 时默认连 ``X.pdf`` 这类"传输时补写了扩展名"的形态也算占用——下载前无法
    预知最终扩展名，只看 ``X`` 会漏判。书名里的 ``[日]`` 是 glob 元字符，必须转义后再匹配。
    """
    if dotted is None:
        dotted = not suffix
    exact = directory / (stem + suffix)
    if exact.exists() and exact != ignore:
        return True
    if not dotted:
        return False
    return any(path != ignore and path.is_file() for path in directory.glob(glob.escape(stem) + ".*"))


def free_stem(directory: Path, stem: str, suffix: str = "", ignore: Path | None = None,
              dotted: bool | None = None, reserved: set | None = None) -> str:
    """没被占用就原样返回；占着则依次试 ``_1``、``_2``……每个书名各自从 1 数起。

    ``reserved`` 是调用方的进程内占号集合：并发任务同时来取名时，只有盘上的文件不算占用，
    别人刚占下、还没落盘的名字同样要跳过，否则两个任务会写进同一个文件互相覆盖。
    """
    candidate = stem
    index = 0
    while name_taken(directory, candidate, suffix, ignore=ignore, dotted=dotted) or (
        reserved is not None and str(directory / candidate) in reserved
    ):
        index += 1
        candidate = "%s_%d" % (stem, index)
    if reserved is not None:
        reserved.add(str(directory / candidate))
    return candidate


class ZlibError(Exception):
    """Base class for every failure raised by the client."""

    code = "zlib_error"

    def __init__(self, message: str = "", *, code: str = None, http_status: int = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.http_status = http_status

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "http_status": self.http_status}


class LoginFailed(ZlibError):
    code = "login_failed"


class NoProfileError(ZlibError):
    code = "no_profile"


class ParseFailed(ZlibError):
    code = "parse_failed"


class EmptyQueryError(ZlibError):
    code = "empty_query"


class NoIdError(ZlibError):
    code = "no_id"


class ZlibConfigError(ZlibError):
    code = "config_error"


class ZlibTimeout(ZlibError):
    code = "timeout"


def clamp_count(count: int) -> int:
    if count < MIN_COUNT:
        return MIN_COUNT
    if count > MAX_COUNT:
        return MAX_COUNT
    return count


def normalize_domain(domain: str) -> str:
    """Return a bare host, rejecting anything outside DOMAIN_CHOICES."""
    host = (domain or DEFAULT_DOMAIN).strip().lower()
    for prefix in ("https://", "http://"):
        if host.startswith(prefix):
            host = host[len(prefix):]
    host = host.rstrip("/")
    if host not in DOMAIN_CHOICES:
        raise ZlibConfigError(
            "Unsupported domain: %s. Choose one of: %s" % (host, ", ".join(DOMAIN_CHOICES))
        )
    return host



class Extension(Enum):
    TXT = "TXT"
    PDF = "PDF"
    FB2 = "FB2"
    EPUB = "EPUB"
    LIT = "LIT"
    MOBI = "MOBI"
    RTF = "RTF"
    DJV = "DJV"
    DJVU = "DJVU"
    AZW = "AZW"
    AZW3 = "AZW3"

class OrderOptions(Enum):
    POPULAR = "popular"
    NEWEST = "date_created"
    RECENT = "date_updated"

class Language(Enum):
    ARABIC = "arabic"
    ARMENIAN = "armenian"
    AZERBAIJANI = "azerbaijani"
    BENGALI = "bengali"
    CHINESE = "chinese"
    DUTCH = "dutch"
    ENGLISH = "english"
    FRENCH = "french"
    GEORGIAN = "georgian"
    GERMAN = "german"
    GREEK = "greek"
    HINDI = "hindi"
    INDONESIAN = "indonesian"
    ITALIAN = "italian"
    JAPANESE = "japanese"
    KOREAN = "korean"
    MALAYSIAN = "malaysian"
    PASHTO = "pashto"
    POLISH = "polish"
    PORTUGUESE = "portuguese"
    RUSSIAN = "russian"
    SERBIAN = "serbian"
    SPANISH = "spanish"
    TELUGU = "telugu"
    THAI = "thai"
    TURKISH = "turkish"
    UKRAINIAN = "ukrainian"
    URDU = "urdu"
    VIETNAMESE = "vietnamese"
    ABKHAZIAN = "abkhazian"
    AFAR = "afar"
    AFRIKAANS = "afrikaans"
    AKAN = "akan"
    YORUBA = "yoruba"
    ZHUANG = "zhuang"
    ZULU = "zulu"
    ALBANIAN = "albanian"
    AMHARIC = "amharic"
    ARAGONESE = "aragonese"
    ASSAMESE = "assamese"
    AVARIC = "avaric"
    AVESTAN = "avestan"
    AYMARA = "aymara"
    BAMBARA = "bambara"
    BASHKIR = "bashkir"
    BASQUE = "basque"
    BELARUSIAN = "belarusian"
    BERBER = "berber"
    BISLAMA = "bislama"
    BOSNIAN = "bosnian"
    BRETON = "breton"
    BULGARIAN = "bulgarian"
    BURMESE = "burmese"
    CATALAN = "catalan"
    CENTRAL_KHMER = "central_khmer"
    CHAMORRO = "chamorro"
    CHECHEN = "chechen"
    CHICHEWA = "chichewa"
    CHURCH_SLAVIC = "church_slavic"
    CHUVASH = "chuvash"
    CORNISH = "cornish"
    CORSICAN = "corsican"
    CREE = "cree"
    CRIMEAN = "crimean"
    CROATIAN = "croatian"
    CZECH = "czech"
    DANISH = "danish"
    DIVEHI = "divehi"
    DZONGKHA = "dzongkha"
    ESPERANTO = "esperanto"
    ESTONIAN = "estonian"
    EWE = "ewe"
    FAROESE = "faroese"
    FIJIAN = "fijian"
    FINNISH = "finnish"
    FULAH = "fulah"
    GAELIC = "gaelic"
    GALICIAN = "galician"
    GANDA = "ganda"
    GUARANI = "guarani"
    GUJARATI = "gujarati"
    HAITIAN = "haitian"
    HAUSA = "hausa"
    HEBREW = "hebrew"
    HERERO = "herero"
    HIRI_MOTU = "hiri_motu"
    HUNGARIAN = "hungarian"
    ICELANDIC = "icelandic"
    IDO = "ido"
    IGBO = "igbo"
    INDIGENOUS = "indigenous"
    INTERLINGUA = "interlingua"
    INUKTITUT = "inuktitut"
    INUPIAQ = "inupiaq"
    IRISH = "irish"
    JAVANESE = "javanese"
    KALAALLISUT = "kalaallisut"
    KANNADA = "kannada"
    KANURI = "kanuri"
    KASHMIRI = "kashmiri"
    KAZAKH = "kazakh"
    KIKUYU = "kikuyu"
    KINYARWANDA = "kinyarwanda"
    KIRGHIZ = "kirghiz"
    KOMI = "komi"
    KONGO = "kongo"
    KUANYAMA = "kuanyama"
    KURDISH = "kurdish"
    LAO = "lao"
    LATIN = "latin"
    LATVIAN = "latvian"
    LIMBURGAN = "limburgan"
    LINGALA = "lingala"
    LITHUANIAN = "lithuanian"
    LUBA_KATANGA = "luba-katanga"
    LUXEMBOURGISH = "luxembourgish"
    MACEDONIAN = "macedonian"
    MALAGASY = "malagasy"
    MALAYALAM = "malayalam"
    MALTESE = "maltese"
    MANX = "manx"
    MAORI = "maori"
    MARATHI = "marathi"
    MARSHALLESE = "marshallese"
    MOLDAVIAN = "moldavian"
    MONGOLIAN = "mongolian"
    NAURU = "nauru"
    NAVAJO = "navajo"
    NDONGA = "ndonga"
    NEPALI = "nepali"
    NORTH_NDEBELE = "north_ndebele"
    NORTHERN_SAMI = "northern_sami"
    NORWEGIAN = "norwegian"
    NORWEGIAN_BOKMAL = "norwegian_bokmal"
    NORWEGIAN_NYNORSK = "norwegian_nynorsk"
    OCCIDENTAL = "occidental"
    OCCITAN = "occitan"
    ODIA = "odia"
    OJIBWA = "ojibwa"
    OROMO = "oromo"
    OSSETIAN = "ossetian"
    PALI = "pali"
    PERSIAN = "persian"
    PUNJABI = "punjabi"
    QUECHUA = "quechua"
    ROMANIAN = "romanian"
    ROMANSH = "romansh"
    RUNDI = "rundi"
    SAMOAN = "samoan"
    SANGO = "sango"
    SANSKRIT = "sanskrit"
    SARDINIAN = "sardinian"
    SHONA = "shona"
    SICHUAN_YI = "sichuan_yi"
    SINDHI = "sindhi"
    SINHALA = "sinhala"
    SLOVAK = "slovak"
    SLOVENIAN = "slovenian"
    SOMALI = "somali"
    SOUTH_NDEBELE = "south_ndebele"
    SOUTHERN_SOTHO = "southern_sotho"
    SUNDANESE = "sundanese"
    SWAHILI = "swahili"
    SWATI = "swati"
    SWEDISH = "swedish"
    TAGALOG = "tagalog"
    TAHITIAN = "tahitian"
    TAJIK = "tajik"
    TAMIL = "tamil"
    TATAR = "tatar"
    TIBETAN = "tibetan"
    TIGRINYA = "tigrinya"
    TONGA = "tonga"
    TSONGA = "tsonga"
    TSWANA = "tswana"
    TURKMEN = "turkmen"
    TWI = "twi"
    UIGHUR = "uighur"
    UZBEK = "uzbek"
    VENDA = "venda"
    VOLAPUK = "volapuk"
    WALLOON = "walloon"
    WELSH = "welsh"
    WESTERN_FRISIAN = "western_frisian"
    WOLOF = "wolof"
    XHOSA = "xhosa"
    YIDDISH = "yiddish"
