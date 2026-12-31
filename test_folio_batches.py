from datetime import date
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from folio_batches import build, check


def entry(text, role="user", **extra):
    return json.dumps({"type": role, "message": {"content": text}, **extra})


class Batches(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.source = self.base / "Project [1]"
        self.source.mkdir()
        self.output = self.base / "reports"
        for name, size in [("a", 650), ("b", 700), ("c", 1800)]:
            (self.source / (name + ".jsonl")).write_text(entry(name * size) + "\n", encoding="utf-8")

    def run_dir(self, **options):
        return Path(build(self.source, self.output, **options)["run"])

    def test_literal_input_and_repeat_with_changed_filter(self):
        first = self.run_dir(minimum=500, batches=3)
        before = {f.name: f.read_bytes() for f in first.iterdir()}
        second = self.run_dir(minimum=1500, batches=3)
        self.assertNotEqual(first, second)
        self.assertEqual(check(first)["included"], 3)
        self.assertEqual(check(second), dict(inputs=3, included=1, batches=1, omitted=2, texts=1))
        self.assertEqual(json.loads((second / "batch-0001.jsonl").read_bytes())["source"], "c.jsonl")
        self.assertEqual(before, {f.name: f.read_bytes() for f in first.iterdir()})

    def test_unchanged_input_yields_identical_batch_bytes(self):
        a, b = self.run_dir(batches=2), self.run_dir(batches=2)
        self.assertEqual({f.name: f.read_bytes() for f in a.iterdir()},
                         {f.name: f.read_bytes() for f in b.iterdir()})
        records = json.loads((a / "manifest.json").read_bytes())["records"]
        self.assertEqual([r["batch"] for r in records], [1, 2, 1])

    def test_dates_and_empty_selection(self):
        folder = self.run_dir(end=date(1970, 1, 1))
        self.assertEqual(check(folder)["omitted"], 3)
        self.assertEqual([f.name for f in folder.iterdir()], ["manifest.json"])
        for options in (dict(batches=0), dict(minimum=-1), dict(start=date(2010,1,1), end=date(2009,1,1))):
            with self.assertRaises(ValueError):
                self.run_dir(**options)

    def test_bom_unicode_blocks_and_short_responses(self):
        body = [entry("好"), entry("skip", isMeta=True), entry("background", role="system"),
                entry([{"type": "tool_result"}, {"type": "text", "text": "X\nY"}], role="assistant")]
        (self.source / "notes.jsonl").write_text("\n".join(body), encoding="utf-8-sig")
        (self.source / "empty.jsonl").write_text(entry("  "), encoding="utf-8")
        folder = self.run_dir(batches=1)
        rows = [json.loads(line) for line in (folder / "batch-0001.jsonl").read_bytes().splitlines()]
        self.assertEqual(rows[-1]["messages"], [{"role": "user", "text": "好"},
                                                {"role": "assistant", "text": "X\nY"}])
        self.assertEqual(check(folder)["omitted"], 1)

    def test_malformed_input_never_finishes_a_partial_run(self):
        late = self.source / "z.jsonl"
        for value in ('{"type":"user"}', '{"type":"assistant","type":"user"}', "broken", "[]"):
            late.write_text(value, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.run_dir()
            self.assertEqual(list(self.output.iterdir()), [])

    def test_check_detects_incomplete_changed_and_extra_batches(self):
        folder = self.run_dir()
        file = folder / "batch-0001.jsonl"
        original = file.read_bytes()
        for changed in (b"", original + original, original.replace(b"aaa", b"bbb")):
            file.write_bytes(changed)
            with self.assertRaises(ValueError):
                check(folder)
        file.write_bytes(original)
        (folder / "batch-0004.jsonl").write_bytes(original)
        with self.assertRaises(ValueError):
            check(folder)

    def test_cli(self):
        def invoke(*args):
            return subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("folio_batches.py")),
                                   *args], capture_output=True)
        ok = invoke("build", self.source, self.output, "--batches", "2")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        checked = invoke("check", json.loads(ok.stdout)["run"])
        self.assertEqual(json.loads(checked.stdout)["batches"], 2)
        bad = invoke("build", self.source, self.source / "out")
        self.assertEqual((bad.returncode, bad.stdout), (2, b""))


if __name__ == "__main__":
    unittest.main()
