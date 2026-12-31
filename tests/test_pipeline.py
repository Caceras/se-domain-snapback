"""Tests for the daily run: free checks, retries, and nothing lost between runs."""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

from src import index_checker, links, pipeline, registry, state


def report(folder, day, domains):
    rows = [dict({"domain": d, "tld": d[-2:], "release_date": day, "available": True, "checked_at": day + "T08:00:00"}, **x)
            for d, x in domains.items()]
    (Path(folder) / f"{day}.json").write_text(json.dumps({"domains": rows}))


def answer(text=None, data=None, status=200, headers=None):
    r = MagicMock(status_code=status, text=text, headers=headers or {})
    r.json.return_value = data
    if status >= 400:
        r.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status))
    return r


class TestArchiveLookup(unittest.TestCase):
    @patch("src.index_checker.time.sleep")
    @patch("src.index_checker.requests.get")
    def test_retries_then_counts(self, get, sleep):
        get.side_effect = [answer(status=429, headers={"Retry-After": "40"}), requests.exceptions.ReadTimeout("slow"),
                           answer(data=[["urlkey"], ["a"], ["b"]])]
        self.assertEqual(index_checker.check_wayback_index("a.se", attempts=3)["estimated_pages"], 2)
        self.assertGreaterEqual(sleep.call_args_list[0].args[0], 40)

    @patch("src.index_checker.time.sleep")
    @patch("src.index_checker.requests.get")
    def test_failure_is_never_zero_pages(self, get, sleep):
        get.side_effect = requests.exceptions.ReadTimeout("slow")
        result = index_checker.check_wayback_index("a.se", attempts=2)
        self.assertIsNone(result["indexed"])
        self.assertIsNone(result["estimated_pages"])

    @patch("src.index_checker.requests.get")
    def test_empty_list_is_zero_pages(self, get):
        get.return_value = answer(data=[])
        self.assertEqual(index_checker.check_wayback_index("a.se")["estimated_pages"], 0)

    @patch("src.index_checker.check_wayback_index")
    def test_deadline_stops_new_lookups(self, check):
        self.assertEqual(index_checker.check_many(["a.se", "b.se"], deadline=time.monotonic() - 1), 0)
        check.assert_not_called()


class TestRegistry(unittest.TestCase):
    @patch("src.registry.requests.get")
    def test_answers(self, get):
        for text, expected in (("free a.se", True), ("occupied a.se", False), ("free", True),
                               ("free other.se", None), ("<html>busy", None), ("", None)):
            get.return_value = answer(text)
            self.assertIs(registry.is_free("a.se"), expected, text)

    @patch("src.registry.requests.get")
    def test_nu_uses_its_own_address(self, get):
        get.return_value = answer("free a.nu")
        registry.is_free("a.nu")
        self.assertIn("free.iis.nu", get.call_args.args[0])


class TestState(unittest.TestCase):
    def test_failed_and_buggy_lookups_stay_unchecked(self):
        with tempfile.TemporaryDirectory() as d:
            report(d, "2026-04-01", {"bug.se": {"indexed": False, "estimated_pages": 0, "index_source": "wayback"}})
            report(d, "2026-06-01", {
                "failed.se": {"indexed": None, "estimated_pages": None, "index_source": "wayback"},
                "zero.se": {"indexed": False, "estimated_pages": 0, "index_source": "wayback"},
                "real.se": {"indexed": True, "estimated_pages": 7, "index_source": "wayback"}})
            rows = state.from_reports(d)
        self.assertEqual([rows[n]["pages_checked"] != "" for n in ("bug.se", "failed.se", "zero.se", "real.se")],
                         [False, False, True, True])
        self.assertEqual(rows["real.se"]["pages"], 7)

    def test_save_load_merge_keeps_what_was_learned(self):
        with tempfile.TemporaryDirectory() as d:
            report(d, "2026-06-01", {"a.se": {"indexed": None, "estimated_pages": None, "index_source": "wayback"}})
            rows = state.from_reports(d)
            rows["a.se"].update(pages=9, pages_source="wayback", pages_checked="2026-12-31T10:00", free="1", free_checked="2026-12-31T09:00")
            state.save(Path(d) / "s.csv.gz", rows)
            again = state.merge(state.from_reports(d), state.load(Path(d) / "s.csv.gz"))
            self.assertEqual((again["a.se"]["pages"], again["a.se"]["free"]), ("9", "1"))
            report(d, "2027-02-01", {"a.se": {"indexed": None, "estimated_pages": None, "index_source": "wayback"}})
            fresh = state.merge(state.from_reports(d), again)["a.se"]
            self.assertEqual((fresh["release_date"], fresh["free"]), ("2027-02-01", ""))


    def test_swedish_letters_are_readable(self):
        self.assertEqual(state.readable("xn--sder-5qa.se"), "söder.se")
        self.assertEqual(state.readable("plain.se"), "plain.se")


class TestLinks(unittest.TestCase):
    def test_keeps_best_rank_and_only_plain_domains(self):
        rows = {}
        links.add_lines(rows, ["900\t1.0\t5\t0.1\tse.a\t3\n", "7\t1.0\t5\t0.1\tcom.b\t1\n", "8\t1\t5\t0\tse.a.www\t1\n"], "g1")
        links.add_lines(rows, ["400\t1.0\t5\t0.1\tse.a\t4\n", "50\t1.0\t5\t0.1\tnu.c\t1\n"], "g2")
        links.add_lines(rows, ["999\t1.0\t5\t0.1\tse.a\t4\n"], "g3")
        self.assertEqual({k: (int(v["link_rank"]), v["graph"]) for k, v in rows.items()}, {"a.se": (400, "g2"), "c.nu": (50, "g2")})
        with tempfile.TemporaryDirectory() as d:
            links.save(Path(d) / "l.csv.gz", rows, ["g3", "g2", "g1"])
            again, done = links.load(Path(d) / "l.csv.gz")
        self.assertEqual((again["a.se"]["link_rank"], done), ("400", ["g3", "g2", "g1"]))

    def test_best_linked_goes_first(self):
        ranks = {"b.se": {"link_rank": "5"}, "a.se": {"link_rank": "90"}}
        self.assertEqual(sorted(["none.se", "a.se", "b.se"], key=lambda n: pipeline.by_strength(ranks, n)), ["b.se", "a.se", "none.se"])


class TestRun(unittest.TestCase):
    def test_empty_registry_list_fails_loudly(self):
        with patch("src.pipeline.fetch_drop_list", return_value=[]), self.assertRaises(SystemExit):
            pipeline.upcoming()

    def test_whole_run(self):
        feed = {"se": [{"name": "soon.se", "release_at": "2999-01-02"}, {"name": "seen.se", "release_at": "2999-01-01"}],
                "nu": [{"name": "soon.nu", "release_at": "2999-01-02"}]}
        asked, looked = [], []

        def free(name, attempts=2):
            asked.append(name)
            return name == "old.se"

        def pages(name, attempts=1):
            looked.append(name)
            return {"indexed": True, "estimated_pages": 3, "source": "wayback"}

        with tempfile.TemporaryDirectory() as d, patch("src.pipeline.fetch_drop_list", side_effect=lambda t: feed[t]), \
                patch("src.registry.is_free", side_effect=free), patch("src.index_checker.check_wayback_index", side_effect=pages), \
                patch("src.index_checker.time.sleep"):
            blank = {"indexed": None, "estimated_pages": None, "index_source": "wayback"}
            report(d, "2026-06-01", {"old.se": blank, "taken.se": blank})
            report(d, "2999-01-01", {"seen.se": blank})
            file = Path(d) / "state" / "s.csv.gz"
            pipeline.run(1, 0.5, Path(d), file, Path(d) / "none.gz")
            rows = state.load(file)
            self.assertTrue((Path(d) / "2999-01-02.json").exists())
            self.assertEqual(sorted(asked), ["old.se", "taken.se"])       # only released domains
            self.assertEqual(sorted(looked), ["old.se", "seen.se", "soon.nu", "soon.se"])  # never the taken one
            self.assertEqual(rows["old.se"]["pages"], "3")
            self.assertEqual(rows["taken.se"]["free"], "0")
            asked.clear(), looked.clear()
            pipeline.run(1, 0.5, Path(d), file, Path(d) / "none.gz")
            self.assertEqual((asked, looked), (["old.se"], []))           # nothing is repeated


if __name__ == "__main__":
    unittest.main()
