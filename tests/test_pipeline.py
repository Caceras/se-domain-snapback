"""Tests for the daily run: free checks, retries, and nothing lost between runs."""

import csv
import gzip
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

from src import crawls, index_checker, links, pipeline, publish, registry, state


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

    @patch("src.index_checker.time.sleep")
    @patch("src.index_checker.check_wayback_index", return_value={"indexed": None})
    def test_gives_up_when_the_archive_is_down(self, check, sleep):
        index_checker.check_many([f"{i}.se" for i in range(200)])
        self.assertLess(check.call_count, 20)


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
        asked, looked, uploads = [], [], []

        def free(name, attempts=2):
            asked.append(name)
            return name != "taken.se"

        def pages(name, attempts=1):
            looked.append(name)
            return {"indexed": True, "estimated_pages": 3, "source": "wayback"}

        with tempfile.TemporaryDirectory() as d, patch("src.pipeline.fetch_drop_list", side_effect=lambda t: feed[t]), \
                patch("src.registry.is_free", side_effect=free), patch("src.index_checker.check_wayback_index", side_effect=pages), \
                patch("src.index_checker.time.sleep"):
            blank = {"indexed": None, "estimated_pages": None, "index_source": "wayback"}
            report(d, "2026-06-01", {"old.se": blank, "taken.se": blank, "plain.se": blank})
            out = Path(d) / "state"
            out.mkdir()
            history(out / "h.parquet", {"soon.se": 12, "old.se": 40})
            links.save(out / "l.gz", {"plain.se": {"domain": "plain.se", "link_rank": 5, "hosts": 1, "graph": "g"}}, ["g"])

            def go():
                asked.clear(), looked.clear(), uploads.clear()
                pipeline.run(1, 0.5, Path(d), out / "s.csv.gz", out / "l.gz", out / "h.parquet",
                             publish.Publisher(out, lambda path: uploads.append(path.name)))

            go()
            coming = {r["domain"]: r for r in json.loads((Path(d) / "2999-01-02.json").read_text())["domains"]}
            self.assertEqual((coming["soon.se"]["estimated_pages"], coming["soon.nu"]["indexed"]), (12, False))
            self.assertEqual(sorted(asked), ["old.se", "plain.se", "taken.se"])  # only released domains
            self.assertEqual(looked, ["plain.se"])                                # linked, but no crawl saw it
            with gzip.open(out / "domains.csv.gz", "rt", encoding="utf-8") as f:
                rows = {r["domain"]: r for r in csv.DictReader(f)}
            self.assertEqual((rows["old.se"]["pages"], rows["old.se"]["free"], rows["old.se"]["language"]), ("40", "1", "swe"))
            self.assertEqual((rows["soon.se"]["free"], rows["plain.se"]["archive_pages"]), ("", "3"))
            self.assertNotIn("taken.se", rows)                                    # nobody can buy it
            status = json.loads((out / "status.json").read_text())
            self.assertEqual((status["stage"], status["totals"]["free"], status["totals"]["coming"], status["crawls"]), ("idle", 2, 3, 1))
            self.assertEqual(uploads[-2:], ["domains.csv.gz", "status.json"])     # the list goes up before its version number
            feed["se"] = feed["se"][:1]                                           # seen.se was renewed by its owner
            go()
            with gzip.open(out / "domains.csv.gz", "rt", encoding="utf-8") as f:
                self.assertEqual({r["domain"] for r in csv.DictReader(f)}, {"old.se", "plain.se", "soon.se", "soon.nu"})
            self.assertEqual((asked, looked), ([], []))                           # nothing is repeated too early

    def test_valuable_domains_are_asked_about_more_often(self):
        row = lambda name, hours, free="1": {"domain": name, "release_date": "2026-06-01", "free": free,
                                             "free_checked": pipeline.hours_ago(hours) if hours else ""}
        rows = {r["domain"]: r for r in (row("good.se", 5), row("fresh.se", 1), row("dull.se", 5), row("dull-old.se", 30),
                                         row("new.se", 0, ""), row("gone.se", 90, "0"))}
        due = [r["domain"] for r in pipeline.due_for_check(rows, {"good.se", "fresh.se"})]
        self.assertEqual(due, ["new.se", "good.se", "dull-old.se"])

    def test_taken_is_asked_about_again_only_around_the_release(self):
        row = lambda name, day: {"domain": name, "release_date": day, "free": "0", "free_checked": pipeline.hours_ago(5)}
        rows = {r["domain"]: r for r in (row("today.se", pipeline.hours_ago(20)[:10]), row("old.se", "2026-06-01"))}
        self.assertEqual([r["domain"] for r in pipeline.due_for_check(rows, {"today.se", "old.se"})], ["today.se"])

    def test_missing_history_stops_the_run(self):
        with tempfile.TemporaryDirectory() as d, patch("src.pipeline.upcoming", return_value={"2999-01-01": []}), self.assertRaises(SystemExit):
            pipeline.run(1, 0.5, Path(d), Path(d) / "s", Path(d) / "l", Path(d) / "h", publish.Publisher(d))


def history(path, pages):
    con = crawls.connect_local()
    for name, n in pages.items():
        con.execute("INSERT INTO history VALUES (?, '2025-01', '2025-01', 1, ?, ?, 'swe', 'swe')", [name, n, n])
    crawls.save(con, path, ["CC-MAIN-2025-01"])


class TestCrawls(unittest.TestCase):
    def test_counts_and_order_does_not_matter(self):
        def pages(*rows):
            return "(SELECT * FROM (VALUES " + ", ".join(map(str, rows)) + ") t(url_host_tld, url_host_registered_domain, content_languages))"

        new = pages(("se", "a.se", "zho"), ("com", "b.com", "eng"), ("nu", "c.nu", "eng,swe"))
        old = pages(("se", "a.se", "swe"), ("se", "a.se", "swe,eng"), ("se", "a.se", "eng"))
        results = []
        for order in ((("CC-MAIN-2026-10", new), ("CC-MAIN-2024-10", old)), (("CC-MAIN-2024-10", old), ("CC-MAIN-2026-10", new))):
            con = crawls.connect_local()
            for crawl, source in order:
                crawls.add_pages(con, crawl, source)
            with tempfile.TemporaryDirectory() as d:
                crawls.save(con, Path(d) / "h.parquet", [c for c, _ in order])
                results.append(crawls.read(Path(d) / "h.parquet"))
        self.assertEqual(results[0], results[1])
        rows, done = results[0]
        self.assertEqual(set(rows), {"a.se", "c.nu"})
        self.assertEqual(rows["a.se"], {"pages": 3, "first_seen": "2024-10", "last_seen": "2026-10", "crawls": 2,
                                        "language": "swe", "language_last": "zho"})
        self.assertEqual(done, ["CC-MAIN-2024-10", "CC-MAIN-2026-10"])


if __name__ == "__main__":
    unittest.main()
