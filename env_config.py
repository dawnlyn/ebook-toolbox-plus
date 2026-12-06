from pathlib import Path


ENV_FILE = Path(__file__).resolve().parent / ".env"

DOWNLOAD_CONCURRENCY_DEFAULT = 5
DOWNLOAD_CONCURRENCY_MIN = 1
DOWNLOAD_CONCURRENCY_MAX = 100

DOWNLOAD_THREADS_DEFAULT = 16
DOWNLOAD_THREADS_MIN = 1
DOWNLOAD_THREADS_MAX = 32


def clamp_concurrency(value) -> int:
    """Keep the parallel download count inside the supported range."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return DOWNLOAD_CONCURRENCY_DEFAULT
    return max(DOWNLOAD_CONCURRENCY_MIN, min(DOWNLOAD_CONCURRENCY_MAX, number))


def clamp_threads(value) -> int:
    """Keep the per-file connection count inside the supported range."""
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return DOWNLOAD_THREADS_DEFAULT
    return max(DOWNLOAD_THREADS_MIN, min(DOWNLOAD_THREADS_MAX, number))


def _parse_env_line(line: str):
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None, None

    if stripped.startswith("export "):
        stripped = stripped[7:].strip()

    if "=" not in stripped:
        return None, None

    key, value = stripped.split("=", 1)
    key = key.strip()
    value = value.strip()

    if value and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1]

    return key, value


def validate_proxies(raw: str | None) -> list[str]:
    """Split a proxy list and reject entries without a scheme before anything is written."""
    from zlibrary_async_const import ZlibConfigError

    entries = [item.strip() for item in (raw or "").split(",") if item.strip()]
    for entry in entries:
        if "://" not in entry:
            raise ZlibConfigError(f"代理地址需要带协议前缀（http:// 或 socks5://）：{entry}")
    return entries


def load_zlibrary_env(env_path: Path | None = None) -> dict[str, object]:
    """Load Z-Library credentials, proxy list and domain from a project-local .env file."""
    env_path = env_path or ENV_FILE
    config: dict[str, object] = {
        "email": "",
        "password": "",
        "remix_userid": "",
        "remix_userkey": "",
        "proxies": [],
        "domain": "",
        "download_dir": "",
        "download_concurrency": DOWNLOAD_CONCURRENCY_DEFAULT,
        "download_threads": DOWNLOAD_THREADS_DEFAULT,
    }

    if not env_path.exists():
        return config

    with env_path.open("r", encoding="utf-8") as env_file:
        for line in env_file:
            key, value = _parse_env_line(line)
            if not key:
                continue

            if key == "ZLIBRARY_EMAIL":
                config["email"] = value
            elif key == "ZLIBRARY_PASSWORD":
                config["password"] = value
            elif key == "ZLIBRARY_REMIX_USERID":
                config["remix_userid"] = value
            elif key == "ZLIBRARY_REMIX_USERKEY":
                config["remix_userkey"] = value
            elif key == "ZLIBRARY_PROXIES":
                config["proxies"] = [entry.strip() for entry in value.split(",") if entry.strip()]
            elif key == "ZLIBRARY_DOMAIN":
                config["domain"] = value.strip()
            elif key == "ZLIBRARY_DOWNLOAD_DIR":
                config["download_dir"] = value.strip().replace("\\", "/")
            elif key == "ZLIBRARY_DOWNLOAD_CONCURRENCY":
                config["download_concurrency"] = clamp_concurrency(value)
            elif key == "ZLIBRARY_DOWNLOAD_THREADS":
                config["download_threads"] = clamp_threads(value)

    return config
