"""Asynchronous Z-Library eAPI client.

Ported from the Bipinkrish Zlibrary-API single-file client (MIT); the transport
is now curl_cffi so requests carry a browser TLS fingerprint.

Every request method is a coroutine, so a client must be created and logged in
with ``await``. One session is reused for the lifetime of the client.
"""

from __future__ import annotations

from curl_cffi.requests import AsyncSession

DEFAULT_DOMAIN = "1lib.sk"
TIMEOUT_TOTAL = 180.0

HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded",
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "accept-language": "en-US,en;q=0.9",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/110.0.0.0 Safari/537.36",
}


class WafBlocked(RuntimeError):
    """The endpoint answered with a non-JSON body, typically a DiamWall gate page."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _json_payload(response, path: str) -> dict:
    try:
        return response.json()
    except ValueError as exc:
        raise WafBlocked(
            "HTTP %s 返回的不是 JSON（疑似 DiamWall 拦截页）: %s" % (response.status_code, path),
            response.status_code,
        ) from exc


class Zlibrary:
    def __init__(
        self,
        email: str = None,
        password: str = None,
        remix_userid: int | str = None,
        remix_userkey: str = None,
        domain: str = DEFAULT_DOMAIN,
        proxies: list = None,
        timeout: float = TIMEOUT_TOTAL,
    ):
        self.domain = domain
        self.timeout = timeout
        self.email = ""
        self.name = ""
        self.kindle_email = ""
        self.remix_userid = ""
        self.remix_userkey = ""
        self._session: AsyncSession | None = None
        self.last_status: int | None = None
        self._proxies = self._fold_proxies(proxies)
        self._pending_credentials = None
        self._pending_tokens = None

        if email is not None and password is not None:
            self._pending_credentials = (email, password)
        elif remix_userid is not None and remix_userkey is not None:
            self._pending_tokens = (remix_userid, remix_userkey)

    @staticmethod
    def _fold_proxies(proxies) -> dict | None:
        if not proxies:
            return None
        if not isinstance(proxies, (list, tuple)):
            raise ValueError("proxies must be a list of proxy URLs")
        first = str(proxies[0]).strip()
        if not first:
            return None
        return {"http": first, "https": first}

    @property
    def _cookies(self) -> dict:
        cookies = {"siteLanguageV2": "en"}
        if self.remix_userid and self.remix_userkey:
            cookies["remix_userid"] = str(self.remix_userid)
            cookies["remix_userkey"] = self.remix_userkey
        return cookies

    async def _ensure_session(self) -> AsyncSession:
        if self._session is None:
            self._session = await AsyncSession(
                impersonate="chrome124",
                headers=HEADERS,
                proxies=self._proxies,
                timeout=self.timeout,
            ).__aenter__()
        return self._session

    async def close(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            await session.__aexit__(None, None, None)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    def _set_values(self, response: dict) -> dict:
        if not response or not response.get("success"):
            return response
        user = response["user"]
        self.email = user["email"]
        self.name = user["name"]
        self.kindle_email = user["kindle_email"]
        self.remix_userid = str(user["id"])
        self.remix_userkey = user["remix_userkey"]
        return response

    @property
    def base(self) -> str:
        host = self.domain if "://" in self.domain else "https://" + self.domain
        return host.rstrip("/")

    async def _get(self, path: str, params: dict = None, cookies: dict = None) -> dict:
        if not self.is_logged_in() and cookies is None:
            return {}
        session = await self._ensure_session()
        response = await session.get(
            self.base + path,
            params=params or {},
            cookies=cookies or self._cookies,
            timeout=self.timeout,
        )
        self.last_status = response.status_code
        return _json_payload(response, path)

    async def _post(self, path: str, data: dict = None, override: bool = False) -> dict:
        if not self.is_logged_in() and not override:
            return {}
        session = await self._ensure_session()
        response = await session.post(
            self.base + path,
            data=data or {},
            cookies=self._cookies,
            timeout=self.timeout,
        )
        self.last_status = response.status_code
        return _json_payload(response, path)

    async def login(self, email: str, password: str) -> dict:
        return self._set_values(
            await self._post("/eapi/user/login", {"email": email, "password": password}, override=True)
        )

    async def login_with_token(self, remix_userid: int | str, remix_userkey: str) -> dict:
        return self._set_values(
            await self._get(
                "/eapi/user/profile",
                cookies={"siteLanguageV2": "en", "remix_userid": str(remix_userid), "remix_userkey": remix_userkey},
            )
        )

    async def connect(self) -> "Zlibrary":
        """Complete the credentials supplied to the constructor, if any."""
        if self._pending_credentials:
            await self.login(*self._pending_credentials)
            self._pending_credentials = None
        elif self._pending_tokens:
            await self.login_with_token(*self._pending_tokens)
            self._pending_tokens = None
        return self

    async def get_profile(self) -> dict:
        return await self._get("/eapi/user/profile")

    async def get_most_popular(self, switch_language: str = None) -> dict:
        params = {"switch-language": switch_language} if switch_language is not None else None
        return await self._get("/eapi/book/most-popular", params)

    async def get_recently(self) -> dict:
        return await self._get("/eapi/book/recently")

    async def get_user_recommended(self) -> dict:
        return await self._get("/eapi/user/book/recommended")

    async def delete_user_book(self, bookid: int | str) -> dict:
        return await self._get(f"/eapi/user/book/{bookid}/delete")

    async def unsave_user_book(self, bookid: int | str) -> dict:
        return await self._get(f"/eapi/user/book/{bookid}/unsave")

    async def get_book_formats(self, bookid: int | str, hashid: str) -> dict:
        return await self._get(f"/eapi/book/{bookid}/{hashid}/formats")

    async def get_donations(self) -> dict:
        return await self._get("/eapi/user/donations")

    async def get_user_downloaded(
        self, order: str = None, page: int = None, limit: int = None
    ) -> dict:
        params = {
            key: value
            for key, value in {"order": order, "page": page, "limit": limit}.items()
            if value is not None
        }
        return await self._get("/eapi/user/book/downloaded", params)

    async def get_extensions(self) -> dict:
        return await self._get("/eapi/info/extensions")

    async def get_domains(self) -> dict:
        return await self._get("/eapi/info/domains")

    async def get_languages(self) -> dict:
        return await self._get("/eapi/info/languages")

    async def get_plans(self, switch_language: str = None) -> dict:
        params = {"switch-language": switch_language} if switch_language is not None else None
        return await self._get("/eapi/info/plans", params)

    async def get_user_saved(
        self, order: str = None, page: int = None, limit: int = None
    ) -> dict:
        params = {
            key: value
            for key, value in {"order": order, "page": page, "limit": limit}.items()
            if value is not None
        }
        return await self._get("/eapi/user/book/saved", params)

    async def get_info(self, switch_language: str = None) -> dict:
        params = {"switch-language": switch_language} if switch_language is not None else None
        return await self._get("/eapi/info", params)

    async def hide_banner(self) -> dict:
        return await self._get("/eapi/user/hide-banner")

    async def recover_password(self, email: str) -> dict:
        return await self._post("/eapi/user/password-recovery", {"email": email}, override=True)

    async def make_registration(self, email: str, password: str, name: str) -> dict:
        return await self._post(
            "/eapi/user/registration",
            {"email": email, "password": password, "name": name},
            override=True,
        )

    async def resend_confirmation(self) -> dict:
        return await self._post("/eapi/user/email/confirmation/resend")

    async def save_book(self, bookid: int | str) -> dict:
        return await self._get(f"/eapi/user/book/{bookid}/save")

    async def send_to(self, bookid: int | str, hashid: str, totype: str) -> dict:
        return await self._get(f"/eapi/book/{bookid}/{hashid}/send-to-{totype}")

    async def get_book_info(
        self, bookid: int | str, hashid: str, switch_language: str = None
    ) -> dict:
        params = {"switch-language": switch_language} if switch_language is not None else None
        return await self._get(f"/eapi/book/{bookid}/{hashid}", params)

    async def get_similar(self, bookid: int | str, hashid: str) -> dict:
        return await self._get(f"/eapi/book/{bookid}/{hashid}/similar")

    async def make_token_signin(self, name: str, id_token: str) -> dict:
        return await self._post(
            "/eapi/user/token-sign-in", {"name": name, "id_token": id_token}, override=True
        )

    async def update_info(
        self,
        email: str = None,
        password: str = None,
        name: str = None,
        kindle_email: str = None,
    ) -> dict:
        return await self._post(
            "/eapi/user/update",
            {
                key: value
                for key, value in {
                    "email": email,
                    "password": password,
                    "name": name,
                    "kindle_email": kindle_email,
                }.items()
                if value is not None
            },
        )

    async def search(
        self,
        message: str = None,
        yearFrom: int = None,
        yearTo: int = None,
        languages: str = None,
        extensions: list = None,
        order: str = None,
        page: int = None,
        limit: int = None,
    ) -> dict:
        return await self._post(
            "/eapi/book/search",
            {
                key: value
                for key, value in {
                    "message": message,
                    "yearFrom": yearFrom,
                    "yearTo": yearTo,
                    "languages": languages,
                    "extensions[]": extensions,
                    "order": order,
                    "page": page,
                    "limit": limit,
                }.items()
                if value is not None
            },
        )

    async def get_image(self, book: dict) -> bytes:
        session = await self._ensure_session()
        response = await session.get(book["cover"], timeout=self.timeout)
        if response.status_code == 200:
            return response.content
        return None

    async def download_book(self, book: dict) -> tuple | None:
        payload = await self._get(f"/eapi/book/{book['id']}/{book['hash']}/file")
        record = payload["file"]
        filename = record["description"] + "." + record["extension"]

        download_link = record["downloadLink"]
        headers = dict(HEADERS)
        headers["authority"] = download_link.split("/")[2]

        session = await self._ensure_session()
        response = await session.get(download_link, headers=headers, timeout=self.timeout)
        if response.status_code == 200:
            return filename, response.content
        return None

    def is_logged_in(self) -> bool:
        return bool(self.remix_userid and self.remix_userkey)

    async def send_code(self, email: str, password: str, name: str) -> dict:
        response = await self._post(
            "/papi/user/verification/send-code",
            {
                "email": email,
                "password": password,
                "name": name,
                "rx": 215,
                "action": "registration",
                "site_mode": "books",
                "isSinglelogin": 1,
            },
            override=True,
        )
        if response and response.get("success"):
            response["msg"] = (
                "Verification code is sent to mail, use verify_code to complete registration"
            )
        return response

    async def verify_code(
        self, email: str, password: str, name: str, code: str
    ) -> dict:
        return await self._post(
            "/rpc.php",
            {
                "email": email,
                "password": password,
                "name": name,
                "verifyCode": code,
                "rx": 215,
                "action": "registration",
                "redirectUrl": "",
                "isModa": True,
                "gg_json_mode": 1,
            },
            override=True,
        )

    async def get_downloads_left(self) -> int:
        user = (await self.get_profile())["user"]
        return user.get("downloads_limit", 10) - user.get("downloads_today", 0)
