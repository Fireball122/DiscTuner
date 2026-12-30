"""The library, the DiscImageStudio hand-off and the session behind the window."""

import hashlib
import io
import json
import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from disctuner import calibration, library, procs, session, studio
from disctuner.disc import DiscInfo, DiscState
from disctuner.drives import Drive
from disctuner.paths import RUNTIME_DIR, dis_data_dir, dis_presets_file, find_dis_exe
from disctuner.procs import CancelToken
from disctuner.session import Session, load_last_burn

from .test_disctuner import Sandbox

PRESET = {
    "id": "sony-d21-0-calibrated", "displayName": "DVD+R (SONY/D21/0, Calibrated)", "description": "d",
    "totalSectors": 2295104, "innerRadiusMm": 23.93, "outerRadiusMm": 57.96, "channelBitLengthNm": 133.3,
    "pitchLinear": -4.1e-08, "pitchQuadratic": 9.4e-08, "pitchCubic": -6.5e-08,
}


def presets(family="dvdPresets"):
    return json.loads(dis_presets_file().read_text(encoding="utf-8"))[family]


class Library(Sandbox):
    def shared(self, **changes):
        document = {"format": library.FILE_FORMAT, "version": 1, "family": "dvd", "preset": PRESET, "meta": {}, **changes}
        path = self.root / "shared.disctuner"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_a_calibration_survives_being_saved_shared_and_imported(self):
        library.install_preset("dvd", PRESET)
        library.remember("dvd", PRESET["id"], {"media": "DVD+R", "angle_sigma_deg": 0.12})
        out = self.root / "out.disctuner"
        library.export_to(PRESET["id"], out)
        library.remove(PRESET["id"])
        self.assertEqual((library.records(), presets()), ([], []))

        record = library.import_from(out)
        self.assertEqual(record["meta"]["angle_sigma_deg"], 0.12)
        self.assertEqual(presets(), [PRESET])

    def test_importing_never_replaces_what_is_already_there(self):
        library.install_preset("dvd", {**PRESET, "innerRadiusMm": 24.0})
        record = library.import_from(self.shared())
        self.assertEqual(record["preset"]["id"], "sony-d21-0-2-calibrated")
        self.assertEqual([p["innerRadiusMm"] for p in presets()], [24.0, 23.93])
        again = library.import_from(self.shared())  # the same file twice adds nothing
        self.assertEqual((again["preset"]["id"], len(presets())), ("sony-d21-0-2-calibrated", 2))

    def test_unknown_fields_never_reach_discimagestudio(self):
        library.import_from(self.shared(preset={**PRESET, "surprise": 1, "id": "../../evil"}))
        self.assertEqual(presets(), [{**PRESET, "id": "evil-calibrated"}])

    def test_files_discimagestudio_would_choke_on_are_refused(self):
        for changes in (
            {"format": "other"}, {"version": 2}, {"family": "hd-dvd"}, {"family": ["dvd"]}, {"preset": None},
            {"preset": {**PRESET, "outerRadiusMm": 20}}, {"preset": {**PRESET, "innerRadiusMm": float("nan")}},
            {"preset": {**PRESET, "totalSectors": 10**9}}, {"preset": {**PRESET, "pitchLinear": "1"}},
            {"preset": {**PRESET, "channelBitLengthNm": 0}}, {"preset": {**PRESET, "displayName": ""}},
        ):
            with self.subTest(changes), self.assertRaises(library.LibraryError):
                library.import_from(self.shared(**changes))
        for text in ("not json", "[]", " " * (library.MAX_FILE_BYTES + 1)):
            path = self.root / "bad.disctuner"
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(library.LibraryError):
                library.import_from(path)
        self.assertFalse(dis_presets_file().exists())

    def test_presets_from_earlier_versions_are_listed(self):
        library.install_preset("dvd", PRESET)
        library.install_preset("dvd", {**PRESET, "id": "my-own"})
        self.assertEqual([r["preset"]["id"] for r in library.records()], [PRESET["id"]])

    def test_other_presets_and_settings_are_kept_and_backed_up(self):
        dis_presets_file().parent.mkdir(parents=True)
        dis_presets_file().write_text('{"schemaVersion": 4, "cdPresets": [{"id": "mine"}], "disabledCdPresetIds": ["x"]}')
        library.install_preset("dvd", PRESET)
        data = json.loads(dis_presets_file().read_text(encoding="utf-8"))
        self.assertEqual((data["cdPresets"], data["disabledCdPresetIds"]), ([{"id": "mine"}], ["x"]))
        self.assertTrue(dis_presets_file().with_name("disc-presets.json.disctuner.bak").exists())

    def test_an_unreadable_preset_file_is_left_alone(self):
        dis_presets_file().parent.mkdir(parents=True)
        dis_presets_file().write_text("{ // hand edited")
        with self.assertRaisesRegex(library.LibraryError, "left it alone"):
            library.import_from(self.shared())
        self.assertEqual(dis_presets_file().read_text(), "{ // hand edited")


class Studio(Sandbox):
    def recent(self):
        return json.loads((dis_data_dir() / "recent-projects.json").read_text(encoding="utf-8"))

    def test_the_project_goes_first_and_the_others_stay(self):
        for n in range(14):
            studio.put_first_in_recent(Path(f"C:/p/{n}.discproj"), str(n), "dvd")
        studio.put_first_in_recent(Path("c:/P/9.discproj"), "9", "dvd")
        names = [e["name"] for e in self.recent()]
        self.assertEqual((names[:3], len(names), names.count("9")), (["9", "13", "12"], 12, 1))

    def serve(self, payload, digest):
        latest = {"assets": {arch: {
            "url": studio.RELEASES + "download/v9/DiscImageStudio-v9-win-x64.exe", "sha256": digest, "size": len(payload),
        } for arch in ("win-x64", "win-arm64")}}
        answers = iter([io.BytesIO(json.dumps(latest).encode()), io.BytesIO(payload)])
        return mock.patch.object(studio, "_open", lambda _url: next(answers))

    def test_download_is_kept_only_when_the_checksum_matches(self):
        with self.serve(b"exe", "0" * 64), self.assertRaisesRegex(studio.StudioError, "checksum"):
            studio.download(CancelToken(), lambda _: None)
        self.assertEqual(list(studio.studio_install_dir().iterdir()), [])
        seen = []
        with self.serve(b"exe", hashlib.sha256(b"exe").hexdigest()):
            path = studio.download(CancelToken(), seen.append)
        self.assertEqual((path.read_bytes(), seen[-1], find_dis_exe()), (b"exe", 1.0, path))


@unittest.skipUnless(os.name == "nt", "the burn step runs a PowerShell script")
class Runs(Sandbox):
    BLANK = DiscInfo("E:", DiscState.BLANK, "Drive", "DVD+R", "dvd", "SONY/D21/0", 96)

    def setUp(self):
        super().setUp()
        self.in_drive = self.BLANK
        patch = mock.patch.object(session, "read_disc_info", lambda *_: self.in_drive)
        patch.start()
        self.addCleanup(patch.stop)
        self.session = Session()
        self.session._update(drives=[{"letter": "E:", "name": "Drive"}], drive="E:")
        self.session._scan()

    def run_to_end(self, start):
        start()
        return self.session.settle()

    def test_a_swapped_disc_is_noticed(self):
        count = 0
        self.in_drive = replace(self.BLANK, state=DiscState.WRITTEN)
        with mock.patch.object(session, "optical_letters", lambda: ["E:"]), \
                mock.patch.object(session, "list_drives", lambda: [Drive("E:", "Drive")]), \
                mock.patch.object(session, "disc_token", lambda _: (0, count)), \
                mock.patch.object(session, "WATCH_SECONDS", 0.02):
            watching = Session()
            watching.open()
            self.addCleanup(watching.close)

            def shows(name):
                deadline = time.monotonic() + 5
                while (watching.snapshot()["disc"] or {}).get("state") != name:
                    self.assertLess(time.monotonic(), deadline, name)
                    time.sleep(0.01)

            shows("WRITTEN")
            time.sleep(0.2)
            self.in_drive, count = self.BLANK, 1
            shows("BLANK")

    def test_a_run_ends_with_a_calibration_in_the_library(self):
        state = self.run_to_end(self.session.start)
        self.assertEqual((state["view"], state["error"]), ("done", None))
        self.assertEqual([p["r"] for p in state["run"]["points"]], [29, 38, 47])
        self.assertEqual([c["id"] for c in state["library"]], ["sony-d21-0-calibrated"])
        self.assertIsNone(load_last_burn())

    def test_a_swapped_disc_is_never_burned(self):
        self.in_drive = DiscInfo("E:", DiscState.BLANK, "Drive", "DVD-R", "dvd", "OTHER", 96)
        state = self.run_to_end(self.session.start)
        self.assertIn("changed", state["error"]["message"])
        self.assertFalse((self.tool / "calls.txt").exists())

    def test_erasing_needs_a_yes(self):
        self.in_drive = DiscInfo("E:", DiscState.ERASABLE, "Drive", "DVD-RW", "dvd", "", 96)
        self.session._scan()
        self.session.start()
        self.assertEqual(self.session.snapshot()["view"], "idle")

    def test_a_burned_disc_can_be_measured_later_without_another_burn(self):
        self.set_plan({"keep": "broken"})
        state = self.run_to_end(self.session.start)
        self.assertTrue(state["error"]["can_measure"])

        later = Session()  # after a restart, with the disc still in the drive
        self.in_drive = DiscInfo("E:", DiscState.WRITTEN, "Drive", "DVD+R", "dvd", "SONY/D21/0", 96)
        later._update(drives=[{"letter": "E:", "name": "Drive"}], drive="E:")
        later._scan()
        self.assertEqual(later.snapshot()["resume"], {"media": "DVD+R", "mid": "SONY/D21/0"})
        self.set_plan({})
        later.measure_again()
        self.assertEqual(later.settle()["view"], "done")
        self.assertEqual(len(self.calls("random")), 1)

    def test_a_different_disc_is_not_mistaken_for_the_burned_one(self):
        session.save_last_burn(self.BLANK)
        self.in_drive = DiscInfo("E:", DiscState.WRITTEN, "Drive", "DVD+R", "dvd", "OTHER", 96)
        self.session._scan()
        self.assertIsNone(self.session.snapshot()["resume"])

    def test_stopping_returns_to_the_start(self):
        self.session.start()
        time.sleep(0.3)
        self.session.cancel()
        state = self.session.settle()
        self.assertEqual((state["view"], state["notice"]), ("idle", "Stopped."))

    def test_opening_in_discimagestudio(self):
        self.run_to_end(self.session.start)
        exe = self.root / "DiscImageStudio.exe"
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.root)}):
            self.assertEqual(self.session.open_in_studio("sony-d21-0-calibrated"), "missing")
        exe.write_bytes(b"")
        self.session.set_studio(str(exe))
        with mock.patch.object(studio, "is_running", lambda: True):
            self.assertEqual(self.session.open_in_studio("sony-d21-0-calibrated"), "running")
        with mock.patch.object(studio, "is_running", lambda: False), mock.patch.object(studio.subprocess, "Popen") as popen:
            self.assertEqual(self.session.open_in_studio("sony-d21-0-calibrated"), "opened")
        self.assertEqual(popen.call_args.args[0], [str(exe)])
        recent = json.loads((dis_data_dir() / "recent-projects.json").read_text(encoding="utf-8"))
        self.assertTrue(Path(recent[0]["projectPath"]).is_file())


@unittest.skipUnless(RUNTIME_DIR.is_dir(), "needs the real disc-probe: python packaging/build.py runtime")
class Practice(Sandbox):
    def test_the_real_disc_probe_measures_its_simulated_disc_and_nothing_is_installed(self):
        with mock.patch.dict(os.environ, {"DISCTUNER_DISCPROBE": str(RUNTIME_DIR)}), \
                mock.patch.object(procs, "python_exe", lambda: str(RUNTIME_DIR / "python" / "python.exe")), \
                mock.patch.object(calibration.PracticeCalibrator, "STEP_SECONDS", 1):
            app = Session()
            app.practice()
            state = app.settle()
        self.assertEqual((state["view"], state["error"]), ("done", None))
        self.assertGreater(len(state["run"]["points"]), 20)
        self.assertEqual((state["library"], dis_presets_file().exists(), load_last_burn()), ([], False, None))


if __name__ == "__main__":
    unittest.main()
