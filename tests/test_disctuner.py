"""Run with:  python -m unittest discover -s tests"""

import json
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from disctuner import calibration, project
from disctuner.calibration import (
    CalibrationError,
    Calibrator,
    LogLine,
    NewPass,
    Point,
    Progress,
    Stage,
    StageDone,
    read_fit,
    stages_for,
)
from disctuner.disc import DiscInfo, DiscState, parse_info
from disctuner.drives import normalize_letter
from disctuner.media import FAMILIES
from disctuner.procs import Cancelled, CancelToken, python_exe, stream
from disctuner.project import ProjectError, write_project


def report(code=0x1B, status="empty", blank=True, free=2295104, sense=None, cap_last=0, adip=("SONY", "D21", "0"), atip=None):
    return {
        "test_unit_ready": {"sense": sense},
        "inquiry": {"parsed": {"vendor": "HL-DT-ST", "product": "BDDVDRW UH12NS40"}},
        "configuration": {"parsed": {"current_profile": code, "current_profile_name": "whatever"}},
        "disc_information": {"parsed": {"disc_status": status}},
        "track_1": {"parsed": {"blank": blank, "free_blocks": free, "track_start": 0}},
        "capacity": {"parsed": {"last_lba": cap_last}},
        "dvd_plus_adip_11": {"parsed": {"manufacturer_id": adip[0], "media_type_id": adip[1], "product_revision": adip[2]} if adip else {}},
        "atip": {"parsed": atip or {}},
    }


class ParseInfo(unittest.TestCase):
    def test_blank_dvd_plus_r(self):
        disc = parse_info("e:", report())
        self.assertEqual(disc.state, DiscState.BLANK)
        self.assertEqual((disc.drive, disc.media, disc.family, disc.mid, disc.sectors),
                         ("E:", "DVD+R", "dvd", "SONY/D21/0", 2295104))

    def test_dvd_minus_r_is_recognised_by_profile_code(self):
        # disc-probe names this profile "DVD-R Sequential"; matching on the name would miss it
        disc = parse_info("E:", report(code=0x11, adip=None))
        self.assertEqual((disc.state, disc.media, disc.family), (DiscState.BLANK, "DVD-R", "dvd"))

    def test_blank_cd_r_uses_atip_for_identity_and_size(self):
        disc = parse_info("E:", report(code=0x09, free=0, adip=None,
                                        atip={"leadin_start_msf": "97:26:66", "last_leadout_start_lba": 359847}))
        self.assertEqual((disc.state, disc.family, disc.mid, disc.sectors), (DiscState.BLANK, "cd", "ATIP 97:26:66", 359847))

    def test_blu_ray_without_a_reported_capacity(self):
        disc = parse_info("E:", report(code=0x42, free=0, adip=None))
        self.assertEqual((disc.state, disc.family, disc.sectors), (DiscState.BLANK, "bd", 0))

    def test_written_r_disc_is_not_calibratable(self):
        disc = parse_info("E:", report(status="complete", blank=False, free=0, cap_last=2295103))
        self.assertEqual((disc.state, disc.sectors, disc.can_calibrate), (DiscState.WRITTEN, 2295104, False))

    def test_written_rewritable_can_be_erased(self):
        disc = parse_info("E:", report(code=0x14, status="complete", blank=False, free=0, cap_last=2295103))
        self.assertEqual((disc.state, disc.can_calibrate, disc.needs_erase), (DiscState.ERASABLE, True, True))

    def test_unsupported_discs_say_why(self):
        dual = parse_info("E:", report(code=0x2B))
        self.assertEqual((dual.state, dual.media), (DiscState.UNSUPPORTED, "DVD+R DL"))
        self.assertIn("Dual-layer", dual.reason)
        self.assertEqual(parse_info("E:", report(code=0x10)).state, DiscState.UNSUPPORTED)

    def test_blu_rays_that_would_fail_later_are_refused_first(self):
        self.assertEqual(parse_info("E:", report(code=0x41, free=12_219_392)).state, DiscState.BLANK)
        dual = parse_info("E:", report(code=0x41, free=24_438_784))
        self.assertEqual((dual.state, dual.media), (DiscState.UNSUPPORTED, "BD-R DL"))
        used = parse_info("E:", report(code=0x43, status="complete", blank=False, free=0, cap_last=12_219_391))
        self.assertEqual(used.state, DiscState.UNSUPPORTED)
        self.assertIn("BD-RE", used.reason)

    def test_tray_and_missing_disc_come_from_sense(self):
        self.assertEqual(parse_info("E:", report(code=0, sense="2/3A/02")).state, DiscState.TRAY_OPEN)
        self.assertEqual(parse_info("E:", report(code=0, sense="2/3A/00")).state, DiscState.NO_DISC)
        self.assertEqual(parse_info("E:", report(code=0, sense="2/04/01")).state, DiscState.LOADING)
        self.assertEqual(parse_info("E:", report(code=0)).state, DiscState.NO_DISC)


class Parsers(unittest.TestCase):
    def test_percent_lines(self):
        self.assertAlmostEqual(calibration.parse_percent("   37.5 %"), 0.375)
        self.assertIsNone(calibration.parse_percent("37 sectors"))

    def test_radius_grows_with_the_area_written(self):
        self.assertAlmostEqual(calibration.radius_at(0), 24)
        self.assertAlmostEqual(calibration.radius_at(1), 58)
        self.assertGreater(calibration.radius_at(0.5), 41)  # half the data is well past half the radius

    def test_fits_from_angle_ladders_and_period_fits(self):
        angular = read_fit({"fit": {"pitch_um_at_bit": 0.7395, "residual_rms_deg": 0.31}})
        self.assertEqual((angular.pitch_um, angular.residual_deg, angular.radii_only), (0.7395, 0.31, False))
        period = read_fit({"fit": {"model": "clv", "pitch_um": 0.32, "zones_used": 9}})
        self.assertEqual((period.pitch_um, period.residual_deg, period.radii_only), (0.32, None, True))
        with self.assertRaises(KeyError):
            read_fit({"fit": {}})

    def test_preset_identity_keeps_existing_dvd_ids(self):
        disc = DiscInfo("E:", DiscState.BLANK, media="DVD+R", family="dvd", mid="SONY/D21/0", sectors=1)
        self.assertEqual(calibration.preset_identity(disc), ("DVD+R (SONY/D21/0, Calibrated)", "sony-d21-0-calibrated"))

    def test_preset_identity_without_a_manufacturer_code(self):
        disc = DiscInfo("E:", DiscState.BLANK, media="BD-R", family="bd")
        self.assertEqual(calibration.preset_identity(disc), ("BD-R (Calibrated)", "bd-r-calibrated"))

    def test_pattern_shrinks_for_smaller_discs(self):
        cd = FAMILIES["cd"]
        self.assertEqual(cd.pattern_length(359_847), 359_600)  # 80 minutes
        self.assertEqual(cd.pattern_length(333_000), 333_000 - 247)  # 74 minutes
        self.assertEqual(cd.pattern_length(0), 359_600)
        self.assertEqual(FAMILIES["dvd"].pattern_length(2_298_496), 2_295_104)  # DVD-R holds more

    def test_erase_step_only_for_rewritables(self):
        blank = DiscInfo("E:", DiscState.BLANK, media="DVD-R", family="dvd")
        used_rw = DiscInfo("E:", DiscState.ERASABLE, media="DVD-RW", family="dvd")
        self.assertNotIn(Stage.ERASE, stages_for(blank))
        self.assertEqual(stages_for(used_rw)[0], Stage.ERASE)

    def test_drive_letters_are_validated_before_reaching_a_shell(self):
        self.assertEqual(normalize_letter("e"), "E:")
        self.assertEqual(normalize_letter("E:\\"), "E:")
        for bad in ("E:'; calc;'", "", "EE:", "1:"):
            with self.assertRaises(ValueError):
                normalize_letter(bad)


class Streaming(unittest.TestCase):
    def test_lines_arrive_while_the_command_runs_and_ticks_fire(self):
        code = "import time\nfor i in range(3):\n    print(i, flush=True); time.sleep(0.4)"
        seen, ticks = [], []
        result = stream([python_exe(), "-c", code], CancelToken(), on_line=seen.append,
                        on_tick=lambda: ticks.append(1), tick_s=0.2)
        self.assertEqual((result.ok, seen), (True, ["0", "1", "2"]))
        self.assertGreaterEqual(len(ticks), 2)

    def test_cancel_stops_the_child_promptly(self):
        token = CancelToken()
        threading.Timer(0.5, token.cancel).start()
        started = time.monotonic()
        with self.assertRaises(Cancelled):
            stream([python_exe(), "-c", "import time; time.sleep(30)"], token)
        self.assertLess(time.monotonic() - started, 5)


FAKE_DISCPROBE = {
    "discprobe/__init__.py": "",
    "discprobe/__main__.py": textwrap.dedent("""
        import json, os, sys
        args = sys.argv
        cmd = args[1]
        value = lambda flag, default="": args[args.index(flag) + 1] if flag in args else default
        media, speed = value("--media", "dvd"), value("--speed")
        with open("calls.txt", "a") as f:
            f.write(" ".join(args[1:]) + "\\n")
        plan = json.load(open("plan.json")).get(speed, "good")

        def event(**fields):
            print(json.dumps(fields), flush=True)

        if cmd == "random":
            print("   50.0 %"); open(value("--output"), "wb").write(b"\\0" * 2048 * int(value("--sectors")))
        elif cmd == "geo":
            print("plain text", file=sys.stderr)
            if plan == "unsteady":
                event(type="log", text="stopped: the drive did not hold a constant speed")
                sys.exit(1)
            if plan == "broken":
                sys.exit("the drive went away")
            out = os.path.join(value("--out"), "geo-" + (speed or "default")); os.makedirs(out, exist_ok=True)
            for i in range(1, 4):
                event(type="progress", stage=f"{'zone' if plan == 'clv' else 'rung'} {i}/3", lba=i * 30, fraction=0.5)
                if plan != "clv":
                    event(type="geo_point", rung=i, lba=i * 30, radius_mm=20 + i * 9, residual_deg=0.1 * i, sigma_deg=0.1)
            fit = {"model": "clv", "pitch_um": 0.32} if plan == "clv" else {
                "pitch_um_at_bit": 0.7395, "residual_rms_deg": 0.31, "angle_sigma_deg": 0.67 if plan == "vague" else 0.12}
            json.dump({"fit": fit}, open(os.path.join(out, "summary.json"), "w"))
            event(type="result", path=out)
        elif cmd == "disexport":
            assert "--install" in args and "--replace" in args
            if json.load(open(value("--geo")))["fit"].get("angle_sigma_deg", 0) > 0.6:
                sys.exit("Not installing this geo result: angle sigma is 0.67 deg; measure this range again.")
            path = value("--dis-presets")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            preset = {"id": value("--id"), "displayName": value("--name"), "innerRadiusMm": 24.0, "outerRadiusMm": 58.0}
            preset["sectors" if media == "cd" else "totalSectors"] = int(value("--sectors"))
            if media != "bd":
                preset.update(pitchLinear=1e-8, pitchQuadratic=0.0, pitchCubic=0.0)
            key = {"cd": "cdPresets", "dvd": "dvdPresets", "bd": "bluRayPresets"}[media]
            json.dump({"schemaVersion": 4, key: [preset]}, open(path, "w"))
        else:
            sys.exit("unexpected " + cmd)
    """),
    "tools/burn_imapi.ps1": textwrap.dedent("""
        param([string]$Drive, [string]$Iso, [double]$Speed, [switch]$Burn, [switch]$Reload)
        if (-not $Iso) { "Media type 18 (DVD), blank: True, free sectors: 320, total: 320, next writable LBA: 0"; return }
        "Image: $Iso, speed $Speed"
        "The drive does not report progress here. Estimate from the write speed: about 1 min."
        "Writing ... (started 00:00:00)"
        "Done in 0.0 min"
    """),
}
FAKE_ERASE = '"Erasing ..."\n"Erased"\n'


class Sandbox(unittest.TestCase):
    """Runs against a fake disc-probe, with every user folder redirected to a temporary one."""

    plan: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tool = self.root / "disc-probe"
        for name, body in FAKE_DISCPROBE.items():
            (self.tool / name).parent.mkdir(parents=True, exist_ok=True)
            (self.tool / name).write_text(body, encoding="utf-8")
        erase = self.root / "erase.ps1"
        erase.write_text(FAKE_ERASE, encoding="utf-8")
        self.set_plan({})
        self.after_burn = DiscInfo("E:", DiscState.WRITTEN)
        self.projects = self.root / "projects"
        for patch in (
            mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "local"), "DISCTUNER_DISCPROBE": str(self.tool)}),
            mock.patch.object(calibration, "read_disc_info", lambda *_: self.after_burn),
            mock.patch.object(calibration, "SETTLE_SECONDS", 1),
            mock.patch.object(calibration, "ERASE_SCRIPT", erase),
            mock.patch.object(calibration.shutil, "disk_usage", lambda _: mock.Mock(free=10**12)),
            mock.patch.object(project, "dis_projects_dir", lambda: self.projects),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def set_plan(self, plan):
        """How the fake drive behaves at each read speed: good, vague, unsteady, clv or broken."""
        (self.tool / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def calls(self, command):
        return [line for line in (self.tool / "calls.txt").read_text().splitlines() if line.startswith(command)]


@unittest.skipUnless(os.name == "nt", "the burn step runs a PowerShell script")
class Pipeline(Sandbox):
    DVD = DiscInfo("E:", DiscState.BLANK, media="DVD+R", family="dvd", mid="SONY/D21/0", sectors=96)
    BLU_RAY = DiscInfo("E:", DiscState.BLANK, media="BD-R", family="bd", sectors=192)

    def run_disc(self, disc):
        events = []
        return Calibrator(self.tool, events.append).run(disc, CancelToken()), events

    def patterns(self):
        return sorted(p.name for p in calibration.patterns_dir().iterdir())

    def test_dvd_run(self):
        result, events = self.run_disc(self.DVD)
        self.assertEqual((result.fit.pitch_um, result.fit.angle_sigma_deg, result.points), (0.7395, 0.12, 3))
        self.assertEqual([e.stage for e in events if isinstance(e, StageDone)], stages_for(self.DVD))
        measured = [e.fraction for e in events if isinstance(e, Progress) and e.stage is Stage.MEASURE]
        self.assertIn(1 / 3, measured)
        self.assertEqual([e.radius_mm for e in events if isinstance(e, Point)], [29, 38, 47])
        self.assertTrue(any(isinstance(e, LogLine) and "Writing" in e.text for e in events))
        self.assertIn("--sectors 96", self.calls("disexport")[0])
        self.assertEqual(self.patterns(), ["random.iso"])  # a DVD pattern is kept for the next disc
        self.assertTrue(result.project.is_file())

    def test_an_imprecise_result_is_measured_again_at_another_speed_without_another_burn(self):
        self.set_plan({"keep": "vague", "5540": "unsteady"})
        result, events = self.run_disc(self.DVD)
        self.assertEqual(result.fit.angle_sigma_deg, 0.12)
        self.assertEqual(sum(isinstance(e, NewPass) for e in events), 2)
        self.assertEqual(sum(isinstance(e, StageDone) and e.stage is Stage.BURN for e in events), 1)

    def test_no_speed_is_good_enough(self):
        self.set_plan(dict.fromkeys(FAMILIES["dvd"].speeds, "vague"))
        with self.assertRaisesRegex(CalibrationError, "(?s)can be measured again.*0.67"):
            self.run_disc(self.DVD)

    def test_a_crash_in_the_measurement_shows_what_it_said(self):
        self.set_plan({"keep": "broken"})
        with self.assertRaisesRegex(CalibrationError, "the drive went away"):
            self.run_disc(self.DVD)

    def test_measuring_a_disc_that_was_burned_earlier(self):
        events = []
        Calibrator(self.tool, events.append).measure_burned(self.DVD, CancelToken())
        self.assertEqual([e.stage for e in events if isinstance(e, StageDone)], stages_for(self.DVD, burned=True))
        self.assertEqual(self.calls("random"), [])

    def test_blu_ray_prefers_a_speed_that_can_place_a_picture(self):
        self.set_plan({"17980": "clv"})
        result, _ = self.run_disc(self.BLU_RAY)
        self.assertFalse(result.fit.radii_only)
        self.assertEqual(self.patterns(), [])  # 25 GB is too much to leave behind

    def test_blu_ray_with_radii_only_says_what_is_left_to_do(self):
        self.set_plan({"17980": "clv", "": "clv"})
        result, events = self.run_disc(self.BLU_RAY)
        self.assertTrue(result.fit.radii_only)
        self.assertIn("Coarse", result.notes[0])
        self.assertTrue(all(e.error_deg is None for e in events if isinstance(e, Point)))

    def test_capacity_comes_from_imapi_when_info_reports_none(self):
        self.run_disc(DiscInfo("E:", DiscState.BLANK, media="BD-R", family="bd", sectors=0))
        self.assertIn("--sectors 320", self.calls("disexport")[0])  # the fake burn script's "free sectors"

    def test_rewritable_disc_is_erased_first_and_burned_disc_still_reads_as_erasable(self):
        disc = DiscInfo("E:", DiscState.ERASABLE, media="DVD-RW", family="dvd", sectors=96)
        self.after_burn = DiscInfo("E:", DiscState.ERASABLE, sectors=96)  # a burned RW disc is not "blank"
        _, events = self.run_disc(disc)
        self.assertEqual([e.stage for e in events if isinstance(e, StageDone)], stages_for(disc))

    def test_a_full_drive_is_noticed_before_the_disc_is_touched(self):
        events = []
        with mock.patch.object(calibration.shutil, "disk_usage", lambda _: mock.Mock(free=10**9)), \
                self.assertRaisesRegex(CalibrationError, "GB free"):
            Calibrator(self.tool, events.append).run(self.DVD, CancelToken())
        self.assertEqual(events, [])

    def test_refuses_discs_it_cannot_calibrate(self):
        for disc in (
            DiscInfo("E:", DiscState.WRITTEN, media="DVD+R", family="dvd", sectors=100),
            DiscInfo("E:", DiscState.UNSUPPORTED, media="DVD+R DL"),
        ):
            with self.assertRaises(CalibrationError):
                self.run_disc(disc)


class CdProject(unittest.TestCase):
    """The project is what anyone imports, so it must carry the installed preset's geometry."""

    PRESET = {
        "id": "atip-97-26-66-calibrated", "displayName": "CD-R (ATIP 97:26:66, Calibrated)",
        "sectors": 359846, "innerRadiusMm": 25.27, "outerRadiusMm": 58.28,
        "pitchLinear": 2.3e-08, "pitchQuadratic": -5.6e-08, "pitchCubic": 4.3e-08,
        "linearVelocityMmPerSecond": 1200,
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.presets = self.folder / "disc-presets.json"
        self.presets.write_text(json.dumps({"cdPresets": [self.PRESET], "dvdPresets": []}), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_project_geometry_is_the_installed_preset(self):
        path = write_project("cd", "atip-97-26-66-calibrated", "CD-R (ATIP 97:26:66, Calibrated)",
                             folder=self.folder / "projects", presets_file=self.presets)
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["discFamily"], "cd")
        self.assertEqual(doc["schemaVersion"], 2)
        self.assertEqual(doc["geometry"], {
            "innerRadiusMm": 25.27, "outerRadiusMm": 58.28, "sectors": 359846,
            "pitchLinear": 2.3e-08, "pitchQuadratic": -5.6e-08, "pitchCubic": 4.3e-08,
            "usableSectors": 359844,  # the app's CD default: two sectors short of the total
        })
        self.assertEqual(doc["layers"], [])
        self.assertEqual(path.name, "CD-R (ATIP 97_26_66, Calibrated).discproj")

    def test_unknown_preset_is_an_error_not_an_empty_project(self):
        with self.assertRaises(ProjectError):
            write_project("cd", "no-such-preset", "x", folder=self.folder, presets_file=self.presets)
        self.assertEqual(list(self.folder.glob("*.discproj")), [])


class DvdProject(unittest.TestCase):
    """DVD presets name the sector count totalSectors; the project wants sectors."""

    PRESET = {
        "id": "dvd-calibrated", "displayName": "DVD+R (Calibrated)",
        "totalSectors": 2295104, "innerRadiusMm": 23.93, "outerRadiusMm": 57.96, "channelBitLengthNm": 133.3,
        "pitchLinear": -4.1e-08, "pitchQuadratic": 9.4e-08, "pitchCubic": -6.5e-08,
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.presets = self.folder / "disc-presets.json"
        self.presets.write_text(json.dumps({"cdPresets": [], "dvdPresets": [self.PRESET]}), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_project_geometry_is_the_installed_preset(self):
        path = write_project("dvd", "dvd-calibrated", "DVD+R (Calibrated)",
                             folder=self.folder / "projects", presets_file=self.presets)
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["discFamily"], "dvd")
        self.assertEqual(doc["geometry"], {
            "innerRadiusMm": 23.93, "outerRadiusMm": 57.96, "sectors": 2295104,
            "pitchLinear": -4.1e-08, "pitchQuadratic": 9.4e-08, "pitchCubic": -6.5e-08,
            "usableSectors": 2294496,  # the app's own DVD project: (total - 608) rounded down to 16
        })
        self.assertFalse(doc["outputs"]["writeCue"])
        self.assertEqual(doc["outputs"]["volumeLabel"], "DISC_IMAGE")

    def test_a_valid_usable_sectors_in_the_preset_wins_and_an_invalid_one_does_not(self):
        for given, expected in ((2294000, 2294000), (2294001, 2294496), (9999999, 2294496)):
            presets = self.folder / f"p{given}.json"
            presets.write_text(json.dumps({"dvdPresets": [{**self.PRESET, "usableSectors": given}]}), encoding="utf-8")
            path = write_project("dvd", "dvd-calibrated", "x", folder=self.folder / "projects", presets_file=presets)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["geometry"]["usableSectors"], expected)


class BluRayProject(unittest.TestCase):
    """A Blu-ray preset has no pitch; the project writes zeros and a bluRay block, as the app does."""

    PRESET = {
        "id": "bd-r-calibrated", "displayName": "BD-R (Calibrated)", "totalSectors": 12219392,
        "innerRadiusMm": 24.65, "outerRadiusMm": 57.7, "invertMapping": True, "usableSectors": 12218368,
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, preset):
        presets = self.folder / "disc-presets.json"
        presets.write_text(json.dumps({"bluRayPresets": [preset]}), encoding="utf-8")
        return write_project("bd", preset["id"], "BD-R (Calibrated)", folder=self.folder / "projects",
                             presets_file=presets)

    def test_project_has_zero_pitch_the_polarity_and_the_blu_ray_family(self):
        doc = json.loads(self._write(self.PRESET).read_text(encoding="utf-8"))
        self.assertEqual(doc["discFamily"], "bd")
        self.assertEqual(doc["geometry"], {
            "innerRadiusMm": 24.65, "outerRadiusMm": 57.7, "sectors": 12219392,
            "pitchLinear": 0.0, "pitchQuadratic": 0.0, "pitchCubic": 0.0, "usableSectors": 12218368,
        })
        self.assertEqual(doc["bluRay"], {"invertMapping": True})
        self.assertEqual(doc["outputs"]["volumeLabel"], "BD_IMAGE")
        self.assertFalse(doc["outputs"]["writeCue"])

    def test_without_a_usable_sectors_the_app_default_is_the_total_rounded_down_to_32(self):
        preset = {k: v for k, v in self.PRESET.items() if k != "usableSectors"}
        preset["totalSectors"] = 12219360  # a multiple of 32, one cluster short of a full layer
        doc = json.loads(self._write(preset).read_text(encoding="utf-8"))
        self.assertEqual(doc["geometry"]["usableSectors"], 12219360)

    def test_a_preset_the_app_would_refuse_is_an_error_not_a_file_that_fails_to_open(self):
        for bad in ({"totalSectors": 12219393}, {"totalSectors": 12219424}, {"outerRadiusMm": 60.5}):
            with self.assertRaises(ProjectError):
                self._write({**self.PRESET, **bad})
        self.assertEqual(list((self.folder / "projects").glob("*.discproj")), [])


@unittest.skipUnless(os.name == "nt", "the Documents lookup is Windows-only")
class DocumentsFolder(unittest.TestCase):
    def test_matches_the_folder_windows_reports(self):
        # DiscImageStudio takes its projects folder from Windows; OneDrive can move Documents off ~/Documents.
        import subprocess

        from disctuner.paths import dis_projects_dir, documents_dir

        reported = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('MyDocuments')"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(os.path.normcase(documents_dir()), os.path.normcase(reported))
        self.assertEqual(dis_projects_dir(), documents_dir() / "DiscImageStudio Projects")


class ExistingProject(CdProject):
    def write(self, **kwargs):
        return write_project("cd", "atip-97-26-66-calibrated", "x", folder=self.folder / "p", presets_file=self.presets, **kwargs)

    def test_a_project_with_a_picture_in_it_is_never_overwritten(self):
        path = self.write()
        doc = {**json.loads(path.read_text(encoding="utf-8")), "layers": [{"kind": "image"}]}
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(json.loads(self.write(replace=False).read_text(encoding="utf-8")), doc)
        self.assertEqual(json.loads(self.write().read_text(encoding="utf-8"))["layers"], [])
        self.assertEqual(json.loads((path.parent / "x (old 1).discproj").read_text(encoding="utf-8")), doc)


if __name__ == "__main__":
    unittest.main()
