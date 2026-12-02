import unittest

from contract import Hold, Release, host_value_equal, trend_response_ok


def response(count, articles=None):
    return {"success": True, "data": {"items": [
        {"trend_id": i + 1, "related_articles": articles or []}
        for i in range(count)
    ]}}


class ContractTests(unittest.TestCase):
    def test_release(self):
        release = Release("a" * 40, "sha256:" + "b" * 64, "sha256:" + "c" * 64)
        self.assertNotEqual(release.manifest_digest, release.image_id)

    def test_bad_release(self):
        valid = ["a" * 40, "sha256:" + "b" * 64, "sha256:" + "c" * 64]
        for index, bad in [(0, "dev"), (0, "a" * 7), (1, "latest"), (2, None)]:
            args = valid.copy()
            args[index] = bad
            with self.subTest(index=index, bad=bad), self.assertRaises(Hold):
                Release(*args)

    def test_oom_default(self):
        self.assertTrue(host_value_equal("OomKillDisable", None, False))
        self.assertFalse(host_value_equal("OomKillDisable", None, True))
        self.assertFalse(host_value_equal("OomKillDisable", False, 0))
        self.assertFalse(host_value_equal("Memory", 0, False))
        self.assertFalse(host_value_equal("ReadonlyRootfs", True, False))

    def test_variable_count(self):
        for count in (0, 1, 31, 32, 33, 50):
            with self.subTest(count=count):
                self.assertTrue(trend_response_ok(response(count)))

    def test_articles_allowed(self):
        self.assertTrue(trend_response_ok(response(2, [{"example": True}])))

    def test_malformed(self):
        for body in (None, {}, {"success": False},
                     {"success": True, "data": {"items": None}}):
            self.assertFalse(trend_response_ok(body))
        for item in ({"trend_id": True, "related_articles": []},
                     {"trend_id": 0, "related_articles": []},
                     {"trend_id": 1}, {"trend_id": 1, "related_articles": None}):
            self.assertFalse(trend_response_ok({"success": True,
                                               "data": {"items": [item]}}))

    def test_duplicate_id(self):
        body = response(2)
        body["data"]["items"][1]["trend_id"] = 1
        self.assertFalse(trend_response_ok(body))


if __name__ == "__main__":
    unittest.main()
