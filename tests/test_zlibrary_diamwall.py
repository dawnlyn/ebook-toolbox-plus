import hashlib
import os
import tempfile
import unittest

import zlibrary_diamwall as dw


CHALLENGE = "0" + "A" * 39
CHALLENGE_PAGE = """<!doctype html><html><head><title>Checking your browser</title></head>
<body>
<script>
var q = '%s';
var names = ['c_token=', 'c_time='];
function probe(a, n1) {
  var s = digest(a);
  if (s[n1] === 0xb0 && (s[n1 + 0x1] === 0x0b)) {
    return true;
  }
  return false;
}
var init = [1732584193, 4023233417, 2562383102, 271733878, 3285377520];
</script>
</body></html>""" % CHALLENGE

SHA256_PAGE = CHALLENGE_PAGE.replace(
    "4023233417, 2562383102", "1779033703, 2562383102"
)
NO_CHALLENGE_PAGE = """<html><head><title>Verifying your browser | DiamWall</title></head>
<body><script>var names = ['c_token='];</script></body></html>"""


class DiamwallDetectionTests(unittest.TestCase):
    def test_detects_both_gate_titles(self):
        self.assertTrue(dw.is_challenge(CHALLENGE_PAGE))
        self.assertTrue(dw.is_challenge("<title>Verifying your browser | DiamWall</title>"))

    def test_rejects_ordinary_page(self):
        self.assertFalse(dw.is_challenge("<html><body>译文经典 Booklist</body></html>"))
        self.assertFalse(dw.is_challenge(""))


class ParseChallengeTests(unittest.TestCase):
    def test_reads_challenge_names_targets_and_algorithm(self):
        spec = dw.parse_challenge(CHALLENGE_PAGE)

        self.assertEqual(spec["challenge"], CHALLENGE)
        self.assertEqual(spec["token_name"], "c_token=")
        self.assertEqual(spec["time_name"], "c_time=")
        self.assertEqual(spec["targets"], (0xB0, 0x0B))
        self.assertEqual(spec["algorithm"], "sha1")
        self.assertEqual(spec["index"], 0)

    def test_targets_are_anchored_on_the_n1_pair(self):
        # The literal 0x1 inside `n1 + 0x1` must not be read as a second target.
        spec = dw.parse_challenge(CHALLENGE_PAGE)
        self.assertEqual(spec["targets"], (0xB0, 0x0B))
        self.assertNotIn(1, spec["targets"])

    def test_sha256_markers_switch_algorithm(self):
        self.assertEqual(dw.parse_challenge(SHA256_PAGE)["algorithm"], "sha256")

    def test_defaults_when_cookie_names_absent(self):
        page = CHALLENGE_PAGE.replace("['c_token=', 'c_time=']", "['unrelated']")
        spec = dw.parse_challenge(page)
        self.assertEqual(spec["token_name"], "c_token=")
        self.assertEqual(spec["time_name"], "c_time=")

    def test_missing_challenge_raises_parse_failed(self):
        from zlibrary_async_const import ParseFailed

        with self.assertRaises(ParseFailed):
            dw.parse_challenge(NO_CHALLENGE_PAGE)


class SolveTests(unittest.TestCase):
    def test_solution_satisfies_digest_at_first_match(self):
        spec = dw.parse_challenge(CHALLENGE_PAGE)
        i, elapsed = dw.solve(spec)

        self.assertIsInstance(i, int)
        self.assertGreaterEqual(elapsed, 0.0)

        want_a, want_b = spec["targets"]
        digest = hashlib.sha1(spec["challenge"].encode() + str(i).encode()).digest()
        self.assertEqual(digest[spec["index"]], want_a)
        self.assertEqual(digest[spec["index"] + 1], want_b)

        # The loop breaks on the first hit, so nothing smaller can qualify.
        for candidate in range(0, i):
            earlier = hashlib.sha1(
                spec["challenge"].encode() + str(candidate).encode()
            ).digest()
            self.assertFalse(
                earlier[spec["index"]] == want_a and earlier[spec["index"] + 1] == want_b,
                "solve skipped a valid index %d" % candidate,
            )

    def test_answer_cookies_are_host_scoped_with_max_age(self):
        spec = dw.parse_challenge(CHALLENGE_PAGE)
        cookies = dw.answer_cookies(spec, 1234, 1.5)

        self.assertEqual(len(cookies), 2)
        self.assertTrue(cookies[0].startswith("c_token=" + CHALLENGE + "1234;"))
        self.assertTrue(cookies[1].startswith("c_time=1.500;"))
        for cookie in cookies:
            self.assertIn("Path=/;", cookie)
            self.assertIn("Max-Age=", cookie)
            self.assertNotIn("Domain=", cookie)

    def test_solve_page_pads_elapsed_time(self):
        result = dw.solve_page(CHALLENGE_PAGE, extra_wait=0.2)

        self.assertTrue(result["token"].startswith(CHALLENGE))
        self.assertEqual(result["cookies"][0].split("=", 1)[0], "c_token")
        self.assertGreaterEqual(result["wall_seconds"], 0.2)
        self.assertGreaterEqual(len(result["cookies"]), 2)

    def test_deadline_reports_no_solution_found(self):
        spec = dw.parse_challenge(CHALLENGE_PAGE)
        spec["targets"] = (0xFF, 0xFF)

        from zlibrary_async_const import ZlibError

        with self.assertRaises(ZlibError):
            dw.solve(spec, deadline=0)


class NoSideEffectTests(unittest.TestCase):
    def test_solving_writes_nothing_to_working_directory(self):
        original = os.getcwd()
        scratch = tempfile.mkdtemp()
        try:
            os.chdir(scratch)
            result = dw.solve_page(CHALLENGE_PAGE, extra_wait=0)
            # Success is asserted first: an empty directory after a failed
            # solve would prove nothing.
            self.assertTrue(result["token"])
            self.assertEqual(os.listdir(scratch), [])
        finally:
            os.chdir(original)


if __name__ == "__main__":
    unittest.main()
