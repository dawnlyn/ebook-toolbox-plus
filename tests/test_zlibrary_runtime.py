import tempfile
import unittest
from pathlib import Path

from zlibrary_runtime import (
    ZLibraryAuth,
    create_zlibrary_client,
    find_pending_result_files,
    load_zlibrary_auth,
)


class ZlibraryRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_load_zlibrary_auth_exchanges_email_password_for_tokens(self):
        captured_kwargs = {}
        calls = []

        class FakeClient:
            def __init__(self, **kwargs):
                captured_kwargs.update(kwargs)

            async def login(self, email, password):
                calls.append(("login", email, password))
                return {"success": True}

            async def get_profile(self):
                calls.append(("get_profile",))
                return {"user": {"id": 42, "remix_userkey": "abc-token"}}

            async def close(self):
                calls.append(("close",))

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_EMAIL=test@example.com\n"
                "ZLIBRARY_PASSWORD=secret123\n"
                "ZLIBRARY_PROXIES=http://proxy.invalid:8080\n",
                encoding="utf-8",
            )

            auth = await load_zlibrary_auth(env_path=env_path, client_factory=FakeClient)

        self.assertEqual(
            captured_kwargs, {"proxies": ["http://proxy.invalid:8080"]}
        )
        self.assertEqual(
            calls,
            [
                ("login", "test@example.com", "secret123"),
                ("get_profile",),
                ("close",),
            ],
        )
        self.assertEqual(auth, ZLibraryAuth(remix_userid="42", remix_userkey="abc-token"))

    async def test_load_zlibrary_auth_uses_existing_tokens_without_login(self):
        class FailingClient:
            def __init__(self, **kwargs):
                raise AssertionError("client_factory should not be called when remix tokens exist")

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_REMIX_USERID=12345\n"
                "ZLIBRARY_REMIX_USERKEY=token-value\n",
                encoding="utf-8",
            )

            auth = await load_zlibrary_auth(env_path=env_path, client_factory=FailingClient)

        self.assertEqual(auth, ZLibraryAuth(remix_userid="12345", remix_userkey="token-value"))

    async def test_client_is_closed_even_when_the_profile_call_fails(self):
        captured = {"closed": False}

        class BrokenClient:
            def __init__(self, **kwargs):
                pass

            async def login(self, email, password):
                return {"success": True}

            async def get_profile(self):
                raise RuntimeError("profile unavailable")

            async def close(self):
                captured["closed"] = True

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_EMAIL=a@b.c\nZLIBRARY_PASSWORD=pw\n", encoding="utf-8"
            )
            with self.assertRaises(RuntimeError):
                await load_zlibrary_auth(env_path=env_path, client_factory=BrokenClient)

        self.assertTrue(captured["closed"])

    async def test_create_zlibrary_client_requires_auth_and_authenticates_tokens(self):
        captured_kwargs = {}
        calls = []

        class FakeClient:
            def __init__(self, **kwargs):
                captured_kwargs.update(kwargs)

            async def login_with_token(self, remix_userid, remix_userkey):
                calls.append(("login_with_token", remix_userid, remix_userkey))
                return {"success": True}

        with self.assertRaises(ValueError):
            await create_zlibrary_client(ZLibraryAuth(), client_factory=FakeClient)

        client = await create_zlibrary_client(
            ZLibraryAuth(remix_userid="123", remix_userkey="token"),
            client_factory=FakeClient,
            proxies=["socks5://proxy.invalid:1080"],
        )

        self.assertIsInstance(client, FakeClient)
        self.assertEqual(
            captured_kwargs,
            {"remix_userid": "123", "remix_userkey": "token", "proxies": ["socks5://proxy.invalid:1080"]},
        )
        self.assertEqual(calls, [("login_with_token", "123", "token")])

    def test_find_pending_result_files_filters_processed_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            first = root_dir / "A" / "处理结果.txt"
            second = root_dir / "B" / "处理结果.txt"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_text("", encoding="utf-8")
            second.write_text("", encoding="utf-8")

            pending_files = find_pending_result_files(root_dir, processed_files={str(first)})

        self.assertEqual(pending_files, [second])


if __name__ == "__main__":
    unittest.main()
