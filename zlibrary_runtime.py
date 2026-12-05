from dataclasses import dataclass
from pathlib import Path

from Zlibrary import Zlibrary
from env_config import load_zlibrary_env


@dataclass
class ZLibraryAuth:
    remix_userid: str = ""
    remix_userkey: str = ""


async def load_zlibrary_auth(
    env_path: Path | None = None,
    client_factory=Zlibrary,
) -> ZLibraryAuth:
    """Resolve remix tokens, deriving them from the account when only a password is on file."""
    env_path = env_path or Path(__file__).resolve().parent / ".env"
    zlibrary_account = load_zlibrary_env(env_path)
    proxies = list(zlibrary_account.get("proxies") or [])

    if zlibrary_account.get("email") and zlibrary_account.get("password"):
        temp_client = client_factory(proxies=proxies or None)
        try:
            await temp_client.login(zlibrary_account["email"], zlibrary_account["password"])
            profile = (await temp_client.get_profile())["user"]
        finally:
            await temp_client.close()
        return ZLibraryAuth(
            remix_userid=str(profile["id"]),
            remix_userkey=profile["remix_userkey"],
        )

    return ZLibraryAuth(
        remix_userid=zlibrary_account.get("remix_userid", ""),
        remix_userkey=zlibrary_account.get("remix_userkey", ""),
    )


async def create_zlibrary_client(auth: ZLibraryAuth, client_factory=Zlibrary, proxies=None):
    if not auth.remix_userid or not auth.remix_userkey:
        raise ValueError("缺少必要的认证信息：remix_userid 和 remix_userkey")

    client = client_factory(
        remix_userid=auth.remix_userid,
        remix_userkey=auth.remix_userkey,
        proxies=proxies,
    )
    await client.login_with_token(auth.remix_userid, auth.remix_userkey)
    return client


def find_pending_result_files(root_dir: Path | str, processed_files: set[str] | list[str] | None = None) -> list[Path]:
    root_dir = Path(root_dir)
    processed_files = set(processed_files or [])
    result_files = sorted(root_dir.rglob("处理结果.txt"))
    return [result_file for result_file in result_files if str(result_file) not in processed_files]
