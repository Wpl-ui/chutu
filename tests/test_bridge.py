"""Check geometry, file boundaries and pointer coordinates without connecting to CAD."""

import contextlib
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pydantic import TypeAdapter, ValidationError
from bridge import driver, geometry as g, service
from bridge.overlay import View

batch = TypeAdapter(g.Batch)
change = TypeAdapter(g.Change)


class GeometryTest(unittest.TestCase):
    def invalid(self, *shapes):
        with self.assertRaises(ValidationError):
            batch.validate_python(list(shapes))

    def test_rejects_bad_shapes(self):
        line = dict(kind="line", start=[0, 0], end=[1, 0])
        self.assertEqual(len(batch.validate_python([line])), 1)
        self.invalid()
        self.invalid(*[line] * 251)
        for bad in (dict(end=[0, 0]), dict(end=[float("nan"), 0]), dict(end=[1e9, 0]), dict(end=["1", 0]),
                    dict(end=[1, 0, 0]), dict(layer="a b"), dict(extra=1), dict(kind="spline")):
            self.invalid({**line, **bad})
        self.invalid(dict(kind="circle", center=[0, 0], radius=0))
        self.invalid(dict(kind="arc", center=[0, 0], radius=1, start_deg=0, end_deg=360))
        self.invalid(dict(kind="polyline", points=[[0, 0], [1, 0]], closed=True))
        self.invalid(dict(kind="polyline", points=[[0, 0], [1, 0], [0, 0]], closed=True))
        for text in ("", " ", "a\nb", "%<\\AcVar Filename>%"):
            self.invalid(dict(kind="text", at=[0, 0], text=text))

    def test_rejects_bad_edits(self):
        for bad in (dict(action="erase"), dict(action="height", height=-1), dict(action="text", text="\x1b")):
            with self.assertRaises(ValidationError):
                change.validate_python(bad)
        self.assertIsNone(change.validate_python(dict(action="dimension", text=None)).text)

    def plan(self, **options):
        return g.Harness(**{**dict(length=1000.0, start="J1", end="J2", origin=[10.0, 20.0], branches=[
            dict(tag="J4", offset=700.0, length=150.0, side="down"),
            dict(tag="J3", offset=300.0, length=200.0, side="up")]), **options})

    def test_harness_dimensions_match_plan(self):
        shapes = g.harness(self.plan())
        batch.validate_python([s.model_dump() for s in shapes])
        spans = [[abs(a - b) for a, b in zip(s.start, s.end)] for s in shapes if isinstance(s, g.Dimension)]
        self.assertCountEqual(spans, [[0, 150], [0, 200], [300, 0], [400, 0], [300, 0], [1000, 0]])
        self.assertTrue(all(s.override is None for s in shapes if isinstance(s, g.Dimension)))
        self.assertLessEqual({"J1", "J2", "J3", "J4"}, {s.text for s in shapes if isinstance(s, g.Text)})

    def test_harness_rejects_ambiguous_plans(self):
        arm = dict(tag="J3", offset=300.0, length=10.0, side="up")
        for bad in (dict(end="J1"), dict(branches=[{**arm, "offset": 1000.0}]),
                    dict(branches=[arm, {**arm, "tag": "J4"}])):
            with self.assertRaises(ValidationError):
                self.plan(**bad)
        with self.assertRaisesRegex(ValueError, "too close"):
            g.harness(self.plan(branches=[arm, {**arm, "tag": "J4", "offset": 301.0}]))

    def test_table_cells_stay_in_their_columns(self):
        spec = g.Table(origin=[0, 0], headers=["Part", "\u540d\u79f0"], rows=[["A-1", "\u8fde\u63a5\u5668"], ["A-2", None]])
        shapes = g.table(spec)
        edges = sorted(s.start[0] for s in shapes if isinstance(s, g.Line) and s.start[0] == s.end[0])
        texts = [s for s in shapes if isinstance(s, g.Text)]
        self.assertEqual((len(edges), len(texts)), (3, 5))
        for t in texts:
            column = 0 if t.text in ("Part", "A-1", "A-2") else 1
            self.assertTrue(edges[column] < t.at[0] < edges[column + 1])
        with self.assertRaises(ValidationError):
            g.Table(origin=[0, 0], headers=["a"], rows=[["1", "2"]])


class FileTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_output_names_stay_in_folder(self):
        folder = self.root / "drawings"
        self.assertEqual(driver.file_at(folder, "\u7ebf\u675f 1.dwg"), folder / "\u7ebf\u675f 1.dwg")
        for name in ("", "../a.dwg", "a/b.dwg", "a\\b.dwg", "C:a.dwg", "a.dwg:x.dwg", "CON.dwg",
                     " a.dwg", "a.dxf", ".dwg", "a\n.dwg", "x" * 140 + ".dwg"):
            with self.subTest(name), self.assertRaises(driver.Stop):
                driver.file_at(folder, name)

    def test_existing_and_missing_files(self):
        (self.root / "a.dwg").write_bytes(b"keep")
        with self.assertRaisesRegex(driver.Stop, "already in use"):
            driver.file_at(self.root, "A.DWG")
        with self.assertRaisesRegex(driver.Stop, "input folder"):
            driver.file_at(self.root, "missing.dwg", source=True)

    def test_linked_folder_is_refused(self):
        link = self.root / "link"
        (self.root / "real").mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(self.root / "real")], check=True, capture_output=True)
        with self.assertRaisesRegex(driver.Stop, "ordinary local"):
            driver.file_at(link, "a.dwg")

    def test_relative_home_is_refused(self):
        with mock.patch.dict(os.environ, CHUTU_HOME="relative"), self.assertRaises(driver.Stop):
            driver.directory()


class StartTest(unittest.TestCase):
    def test_slow_start_is_explained_and_not_repeated(self):
        with (mock.patch.object(driver, "connect", side_effect=driver.Stop("offline")) as attempt,
              self.assertRaisesRegex(driver.Stop, "Do not start it again")):
            driver.wait_for_application(seconds=1.5)
        self.assertTrue(attempt.called)

    def test_unusable_registration_starts_nothing(self):
        for command in ("", "gcad.exe /Automation", "C:\\missing folder\\gcad.exe /Automation"):
            with (self.subTest(command), mock.patch.object(driver, "winreg") as registry,
                  mock.patch.object(driver.subprocess, "Popen") as launch):
                registry.QueryValue.return_value = command
                with self.assertRaisesRegex(driver.Stop, "not found"):
                    driver.start_application("Any")
                launch.assert_not_called()


class RestartTest(unittest.TestCase):
    def test_cad_is_not_restarted_after_it_was_lost(self):
        launches = []

        def connect(launch=False):
            launches.append(launch)
            if online or launch:
                return "app"
            raise driver.Stop("offline")
        with (mock.patch.object(driver, "connect", connect), mock.patch.object(service, "seen", False),
              mock.patch.object(driver, "exclusive", contextlib.nullcontext)):
            online = False
            self.assertEqual(service.cad(lambda app: app, launch=True), "app")
            with self.assertRaisesRegex(ValueError, "Only the user should start it again"):
                service.cad(lambda app: app, launch=True)
            self.assertEqual(launches, [True, False])
            online = True
            self.assertEqual(service.cad(lambda app: app), "app")


class UnsavedWorkTest(unittest.TestCase):
    def test_unsaved_edits_in_any_tab_block_switching(self):
        def tabs(*flags):
            return SimpleNamespace(Documents=[SimpleNamespace(GetVariable=lambda name, f=f: f) for f in flags])
        driver.protected(tabs(0, 20))
        with self.assertRaisesRegex(driver.Stop, "unsaved edits"):
            driver.protected(tabs(0, 21))


class PointerTest(unittest.TestCase):
    def test_model_coordinates_map_to_pixels(self):
        view = View(0, 0, 2000, 1000, 50.0, 50.0, 100.0)
        self.assertEqual(view.pixel([50, 50]), (1000, 500))
        self.assertEqual(view.pixel([60, 60]), (1100, 400))
        self.assertIsNone(view.pixel([500, 50]))


if __name__ == "__main__":
    unittest.main()
