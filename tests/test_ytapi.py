# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Minison434
"""ytapi: parsers on made-up samples, the network is a urlopen mock, storage in a temporary XDG."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "lib"))

from kinolib import ytapi  # noqa: E402

FIX = os.path.join(REPO, "tests", "fixtures")


def _fixture_bytes(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


def _fixture_json(name):
    return json.loads(_fixture_bytes(name).decode("utf-8"))


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


class ParseSearchTest(unittest.TestCase):
    def test_sample(self):
        res = ytapi.parse_search(_fixture_json("search_sample.json"))
        self.assertEqual(len(res), 3)
        first = res[0]
        self.assertEqual(first["id"], "sampleVid01")
        self.assertTrue(first["title"].startswith("A paper boat"))
        self.assertEqual(first["thumb"], "https://i.ytimg.com/vi/sampleVid01/mqdefault.jpg")
        self.assertEqual(set(first), {"id", "title", "channel", "duration", "views", "published", "thumb"})
        self.assertTrue(first["duration"])
        self.assertTrue(first["channel"])

    def test_no_duplicates_and_limit(self):
        base = _fixture_json("search_sample.json")
        r = base["contents"][0]
        many = {"contents": [r, r] + [
            {"videoRenderer": {"videoId": "id%02d" % i, "title": {"simpleText": "t%d" % i}}}
            for i in range(40)
        ]}
        res = ytapi.parse_search(many)
        ids = [v["id"] for v in res]
        self.assertEqual(len(ids), ytapi.MAX_SEARCH)
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(ids[0], "sampleVid01")

    def test_empty_and_garbage(self):
        self.assertEqual(ytapi.parse_search({}), [])
        self.assertEqual(ytapi.parse_search({"contents": [{"videoRenderer": {"title": {}}}]}), [])


class ParseFeedTest(unittest.TestCase):
    def test_sample(self):
        name, items = ytapi.parse_feed(_fixture_bytes("feed_sample.xml"))
        self.assertEqual(name, "Sample Workshop")
        self.assertEqual(len(items), 2)
        iso, v = items[0]
        self.assertTrue(iso.startswith("2026-12-21"))
        self.assertEqual(v["id"], "sampleFed01")
        self.assertEqual(v["channel"], "Sample Workshop")
        self.assertEqual(v["published"], "2026-12-21")
        self.assertEqual(v["views"], "864,360 views")
        self.assertEqual(v["thumb"], "https://i.ytimg.com/vi/sampleFed01/mqdefault.jpg")

    def test_bad_xml(self):
        with self.assertRaises(ytapi.YtError):
            ytapi.parse_feed(b"<feed")


class ParseResolveTest(unittest.TestCase):
    def test_sample(self):
        self.assertEqual(ytapi.parse_resolve(_fixture_json("resolve_sample.json")),
                         "UCsampleResolve000000000")

    def test_not_channel(self):
        self.assertIsNone(ytapi.parse_resolve({"endpoint": {"browseEndpoint": {"browseId": "FEwhat"}}}))
        self.assertIsNone(ytapi.parse_resolve({}))


class ResolveChannelTest(unittest.TestCase):
    CID = "UCsampleFeed000000000000"

    def test_plain_id_no_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network expected")):
            self.assertEqual(ytapi.resolve_channel(self.CID), self.CID)

    def test_channel_url_no_network(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network expected")):
            self.assertEqual(ytapi.resolve_channel("https://www.youtube.com/channel/" + self.CID + "?x=1"),
                             self.CID)

    def test_handle_uses_resolve_url(self):
        calls = []

        def fake(req, timeout=None):
            calls.append((req.full_url, json.loads(req.data.decode("utf-8")), timeout))
            return FakeResponse(_fixture_bytes("resolve_sample.json"))

        with mock.patch("urllib.request.urlopen", side_effect=fake):
            cid = ytapi.resolve_channel("@sample")
        self.assertEqual(cid, "UCsampleResolve000000000")
        self.assertEqual(len(calls), 1)
        url, body, timeout = calls[0]
        self.assertEqual(url, ytapi.RESOLVE_URL)
        self.assertEqual(body["url"], "https://www.youtube.com/@sample")
        self.assertEqual(body["context"]["client"]["clientName"], "WEB")
        self.assertEqual(timeout, 15)

    def test_handle_not_found(self):
        empty = json.dumps({"endpoint": {"browseEndpoint": {"browseId": "FEx"}}}).encode()
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(empty)):
            with self.assertRaises(ytapi.YtError):
                ytapi.resolve_channel("@nosuch")

    def test_garbage_text(self):
        with self.assertRaises(ytapi.YtError):
            ytapi.resolve_channel("just text")

    def test_network_error_is_yterror(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("boom")):
            with self.assertRaises(ytapi.YtError):
                ytapi.search("cat")


class SearchNetworkTest(unittest.TestCase):
    def test_search_posts_context_and_query(self):
        seen = {}

        def fake(req, timeout=None):
            seen["url"] = req.full_url
            seen["body"] = json.loads(req.data.decode("utf-8"))
            seen["timeout"] = timeout
            return FakeResponse(_fixture_bytes("search_sample.json"))

        with mock.patch("urllib.request.urlopen", side_effect=fake):
            res = ytapi.search("  boats ")
        self.assertEqual(len(res), 3)
        self.assertEqual(seen["url"], ytapi.SEARCH_URL)
        self.assertEqual(seen["body"]["query"], "boats")
        self.assertEqual(seen["body"]["context"]["client"]["hl"], "en")
        self.assertEqual(seen["timeout"], 15)

    def test_empty_query(self):
        with self.assertRaises(ytapi.YtError):
            ytapi.search("   ")


class ChannelFeedTest(unittest.TestCase):
    def test_channel_feed_and_name(self):
        cid = "UCsampleFeed000000000000"
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(_fixture_bytes("feed_sample.xml"))) as m:
            name, vids = ytapi.channel_feed_with_name(cid)
            self.assertEqual(m.call_args[0][0].full_url, ytapi.FEED_URL + cid)
        self.assertEqual(name, "Sample Workshop")
        self.assertEqual(len(vids), 2)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(_fixture_bytes("feed_sample.xml"))):
            self.assertEqual(len(ytapi.channel_feed(cid)), 2)

    def test_bad_id(self):
        with self.assertRaises(ytapi.YtError):
            ytapi.channel_feed("not-a-channel")


def _feed_xml(channel, entries):
    """Atom with entries (vid, iso). Minimal, in the shape of a real reply."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
             'xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">',
             "<title>%s</title>" % channel]
    for vid, iso in entries:
        parts.append(
            "<entry><yt:videoId>%s</yt:videoId><title>t %s</title>"
            "<author><name>%s</name></author><published>%s</published></entry>" % (vid, vid, channel, iso))
    parts.append("</feed>")
    return "".join(parts).encode("utf-8")


class SubscriptionsFeedTest(unittest.TestCase):
    def test_merge_sort_and_failure(self):
        feeds = {
            "UCaaaaaaaaaaaaaaaaaaaaaa": _feed_xml("A", [("a1", "2026-01-02T00:00:00+00:00"),
                                                        ("a2", "2026-01-01T00:00:00+00:00")]),
            "UCbbbbbbbbbbbbbbbbbbbbbb": _feed_xml("B", [("b1", "2026-01-03T00:00:00+00:00"),
                                                        ("a1", "2026-01-02T00:00:00+00:00")]),
            "UCccccccccccccccccccccc": None,  # network error
        }

        def fake(req, timeout=None):
            cid = req.full_url.split("channel_id=")[1]
            data = feeds[cid]
            if data is None:
                raise urllib.error.URLError("network down")
            return FakeResponse(data)

        errors = []
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            res = ytapi.subscriptions_feed(list(feeds), errors)
        self.assertEqual([v["id"] for v in res], ["b1", "a1", "a2"])
        self.assertEqual(len(errors), 1)
        self.assertIn("UCccccccccccccccccccccc", errors[0])

    def test_limit_40(self):
        entries = [("v%03d" % i, "2026-01-01T00:%02d:00+00:00" % (i % 60)) for i in range(50)]
        data = _feed_xml("Big", entries)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(data)):
            res = ytapi.subscriptions_feed(["UCaaaaaaaaaaaaaaaaaaaaaa"])
        self.assertEqual(len(res), ytapi.MAX_FEED)

    def test_no_channels(self):
        self.assertEqual(ytapi.subscriptions_feed([]), [])


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kino-yt-")
        self.env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "cfg"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_paths_follow_xdg(self):
        self.assertEqual(ytapi.channels_path(), os.path.join(self.tmp, "cfg", "kino", "channels.json"))
        self.assertEqual(ytapi.history_path(), os.path.join(self.tmp, "state", "kino", "history.json"))

    def test_channels_add_remove(self):
        ytapi.add_channel("UCaaaaaaaaaaaaaaaaaaaaaa", "First")
        ytapi.add_channel("UCaaaaaaaaaaaaaaaaaaaaaa", "Twice")
        ytapi.add_channel("UCbbbbbbbbbbbbbbbbbbbbbb", "Second")
        chans = ytapi.load_channels()
        self.assertEqual(chans, [{"id": "UCaaaaaaaaaaaaaaaaaaaaaa", "name": "First"},
                                 {"id": "UCbbbbbbbbbbbbbbbbbbbbbb", "name": "Second"}])
        ytapi.remove_channel("UCaaaaaaaaaaaaaaaaaaaaaa")
        self.assertEqual([c["name"] for c in ytapi.load_channels()], ["Second"])
        self.assertEqual(sorted(os.listdir(os.path.dirname(ytapi.channels_path()))), ["channels.json"])

    def test_corrupt_channels_is_empty(self):
        os.makedirs(os.path.dirname(ytapi.channels_path()), exist_ok=True)
        with open(ytapi.channels_path(), "w") as f:
            f.write("{not json")
        self.assertEqual(ytapi.load_channels(), [])
        with open(ytapi.channels_path(), "w") as f:
            f.write('[{"id": 5}, "x", {"id": "UCa", "name": "ok"}]')
        self.assertEqual(ytapi.load_channels(), [{"id": "UCa", "name": "ok"}])

    def test_history_unique_newest_first_max(self):
        # the limit is lowered for the test: each write does fsync, seconds on a slow disk
        with mock.patch.object(ytapi, "MAX_HISTORY", 5):
            for i in range(8):
                ytapi.add_history({"id": "v%03d" % i, "title": "t%d" % i, "channel": "c", "thumb": "x"})
            h = ytapi.load_history()
            self.assertEqual(len(h), 5)
            self.assertEqual(h[0]["url"], ytapi.WATCH_URL + "v007")
            ytapi.add_history({"url": ytapi.WATCH_URL + "v005", "title": "again"})
            h = ytapi.load_history()
            self.assertEqual(h[0]["title"], "again")
            self.assertEqual(sum(1 for x in h if x["url"] == ytapi.WATCH_URL + "v005"), 1)
            self.assertEqual(len(h), 5)

    def test_history_clear_and_corrupt(self):
        ytapi.add_history({"id": "abc", "title": "t"})
        ytapi.clear_history()
        self.assertEqual(ytapi.load_history(), [])
        os.makedirs(os.path.dirname(ytapi.history_path()), exist_ok=True)
        with open(ytapi.history_path(), "w") as f:
            f.write("]]")
        self.assertEqual(ytapi.load_history(), [])

    def test_quality_prefs(self):
        self.assertEqual(ytapi.load_quality(), 480)
        ytapi.save_quality(720)
        self.assertEqual(ytapi.load_quality(), 720)
        with self.assertRaises(ytapi.YtError):
            ytapi.save_quality(1080)
        with open(ytapi.prefs_path(), "w") as f:
            f.write('{"quality": 999}')
        self.assertEqual(ytapi.load_quality(), 480)


if __name__ == "__main__":
    unittest.main()
