import importlib.util
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def load_module(module_name: str, module_path: Path):
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class EnvConfigTests(unittest.TestCase):
    def test_loads_email_and_password_from_project_env(self):
        module_path = REPO_ROOT / "env_config.py"
        self.assertTrue(module_path.exists(), "env_config.py should exist")

        module = load_module("env_config", module_path)

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_EMAIL=test@example.com\n"
                "ZLIBRARY_PASSWORD=secret123\n",
                encoding="utf-8",
            )

            config = module.load_zlibrary_env(env_path)

        self.assertEqual(config["email"], "test@example.com")
        self.assertEqual(config["password"], "secret123")
        self.assertEqual(config["remix_userid"], "")
        self.assertEqual(config["remix_userkey"], "")

    def test_loads_remix_tokens_from_project_env(self):
        module_path = REPO_ROOT / "env_config.py"
        self.assertTrue(module_path.exists(), "env_config.py should exist")

        module = load_module("env_config", module_path)

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_REMIX_USERID=12345\n"
                "ZLIBRARY_REMIX_USERKEY=token-value\n",
                encoding="utf-8",
            )

            config = module.load_zlibrary_env(env_path)

        self.assertEqual(config["email"], "")
        self.assertEqual(config["password"], "")
        self.assertEqual(config["remix_userid"], "12345")
        self.assertEqual(config["remix_userkey"], "token-value")


    def test_proxies_and_domain_defaults(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("ZLIBRARY_EMAIL=a@b.c\n", encoding="utf-8")
            config = module.load_zlibrary_env(env_path)

        self.assertEqual(config["proxies"], [])
        self.assertEqual(config["domain"], "")

    def test_proxies_split_on_commas(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                'ZLIBRARY_PROXIES="http://first.example:8080, socks5://second.example:1080 ,  "\n'
                "ZLIBRARY_DOMAIN=z-lib.sk\n",
                encoding="utf-8",
            )
            config = module.load_zlibrary_env(env_path)

        self.assertEqual(
            config["proxies"], ["http://first.example:8080", "socks5://second.example:1080"]
        )
        self.assertEqual(config["domain"], "z-lib.sk")

    def test_unknown_keys_are_still_ignored(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("ZLIBRARY_SOMETHING_ELSE=x\nSOME_OTHER=1\n", encoding="utf-8")
            config = module.load_zlibrary_env(env_path)

        self.assertEqual(
            sorted(config),
            [
                "domain",
                "download_concurrency",
                "download_dir",
                "download_threads",
                "email",
                "password",
                "proxies",
                "remix_userid",
                "remix_userkey",
            ],
        )
        self.assertEqual(config["proxies"], [])

    def test_download_dir_normalizes_backslashes(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")

        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                "ZLIBRARY_DOWNLOAD_DIR=E:\\zth\\books\n",
                encoding="utf-8",
            )
            config = module.load_zlibrary_env(env_path)

        self.assertEqual(config["download_dir"], "E:/zth/books")

    def test_download_dir_defaults_empty(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("ZLIBRARY_EMAIL=a@b.c\n", encoding="utf-8")
            config = module.load_zlibrary_env(env_path)
        self.assertEqual(config["download_dir"], "")

    def test_missing_file_returns_defaults(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        config = module.load_zlibrary_env(Path(tempfile.gettempdir()) / "definitely-absent.env")

        self.assertEqual(config["email"], "")
        self.assertEqual(config["proxies"], [])
        self.assertEqual(config["download_dir"], "")


    def test_download_concurrency_defaults_to_five(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("ZLIBRARY_EMAIL=a@b.c\n", encoding="utf-8")
            config = module.load_zlibrary_env(env_path)
        self.assertEqual(config["download_concurrency"], 5)

    def test_download_concurrency_is_read_and_clamped(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        for raw, expected in (("12", 12), ("1", 1), ("100", 100), ("0", 1), ("-3", 1), ("500", 100), ("abc", 5), ("", 5)):
            with tempfile.TemporaryDirectory() as temp_dir:
                env_path = Path(temp_dir) / ".env"
                env_path.write_text("ZLIBRARY_DOWNLOAD_CONCURRENCY=%s\n" % raw, encoding="utf-8")
                config = module.load_zlibrary_env(env_path)
            self.assertEqual(config["download_concurrency"], expected, raw)

    def test_clamp_concurrency_helper(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        self.assertEqual(module.clamp_concurrency("7"), 7)
        self.assertEqual(module.clamp_concurrency(None), 5)
        self.assertEqual(module.clamp_concurrency(200), 100)

    def test_download_threads_defaults_to_sixteen(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text("ZLIBRARY_EMAIL=a@b.c\n", encoding="utf-8")
            config = module.load_zlibrary_env(env_path)
        self.assertEqual(config["download_threads"], 16)

    def test_download_threads_is_read_and_clamped(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        for raw, expected in (
            ("8", 8),
            ("1", 1),
            ("32", 32),
            ("0", 1),
            ("-4", 1),
            ("64", 32),
            ("abc", 16),
            ("", 16),
        ):
            with tempfile.TemporaryDirectory() as temp_dir:
                env_path = Path(temp_dir) / ".env"
                env_path.write_text("ZLIBRARY_DOWNLOAD_THREADS=%s\n" % raw, encoding="utf-8")
                config = module.load_zlibrary_env(env_path)
            self.assertEqual(config["download_threads"], expected, raw)

    def test_clamp_threads_helper(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")
        self.assertEqual(module.clamp_threads("3"), 3)
        self.assertEqual(module.clamp_threads(None), 16)
        self.assertEqual(module.clamp_threads(99), 32)


    def test_validate_proxies_requires_a_scheme(self):
        module = load_module("env_config", REPO_ROOT / "env_config.py")

        self.assertEqual(module.validate_proxies(""), [])
        self.assertEqual(module.validate_proxies(None), [])
        self.assertEqual(
            module.validate_proxies(" http://a.example:1 , socks5://b.example:2 "),
            ["http://a.example:1", "socks5://b.example:2"],
        )

    def test_validate_proxies_rejects_a_bare_address(self):
        import zlibrary_async_const

        module = load_module("env_config", REPO_ROOT / "env_config.py")

        with self.assertRaises(zlibrary_async_const.ZlibConfigError) as ctx:
            module.validate_proxies("127.0.0.1:8080")
        self.assertIn("协议前缀", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
