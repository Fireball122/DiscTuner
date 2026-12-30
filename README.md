<div align="center">
  <img src="disctuner/web/logo.svg" width="72" alt="">
  <h1>DiscTuner</h1>
  <p>Calibrate a blank CD, DVD or Blu-ray so the pictures you burn onto discs come out straight.</p>
  <p>
    <a href="https://github.com/Fireball122/DiscTuner/releases/latest"><img src="https://img.shields.io/github/v/release/Fireball122/DiscTuner?style=flat-square&color=A27B5C&label=release" alt="Latest release"></a>
    <a href="https://github.com/Fireball122/DiscTuner/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/Fireball122/DiscTuner/ci.yml?branch=main&style=flat-square&label=tests" alt="Test status"></a>
    <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-3F4E4F?style=flat-square" alt="Windows 10 and 11">
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-3F4E4F?style=flat-square" alt="License: MIT"></a>
  </p>
  <p><strong><a href="https://github.com/Fireball122/DiscTuner/releases/latest">Download for Windows</a></strong></p>
</div>

<p align="center">
  <img src="docs/media/demo.gif" width="880" alt="A practice run: the test pattern spreads across the disc from the inside out, then dots appear along one radius as the track is measured">
</p>
<p align="center"><sub>A practice run with a simulated disc. You can try the same one without a burner.</sub></p>

[DiscImageStudio](https://github.com/JiaFeiMiao-K-Cat/DiscImageStudio) burns a visible picture into the data side of a disc. For the picture to line up, it has to know exactly where your burner puts the track on your brand of disc, and that differs from pack to pack. Guess wrong and the picture twists into a spiral.

DiscTuner finds out. It uses up one blank disc from the pack, measures it, and hands the result to DiscImageStudio.

## Get started

1. Download **`DiscTuner-3.0.0-setup.exe`** from the [latest release](https://github.com/Fireball122/DiscTuner/releases/latest) and run it. Nothing else is needed: no Python, no Git, no admin rights. There's also a portable zip.
2. Put in a blank disc from the pack you'll use for your pictures, and press **Calibrate**. You can walk away.
3. Press **Open in DiscImageStudio**. If you don't have it, DiscTuner downloads it for you.
4. Open the project at the top of the Recent list, drop in your picture, and burn it on the next disc from the pack.

> **Windows says "Windows protected your PC"?** The installer isn't signed, because certificates cost money every year. Choose **More info**, then **Run anyway**. To check the file first, compare it with `SHA256SUMS.txt` in the release.

<table>
  <tr>
    <td width="50%"><img src="docs/media/ready.png" alt="DiscTuner with a blank DVD+R in the drive, ready to calibrate"></td>
    <td width="50%"><img src="docs/media/discimagestudio.png" alt="The calibrated project open in DiscImageStudio, waiting for a picture"></td>
  </tr>
  <tr>
    <td align="center"><sub>Put in a disc and it's recognised</sub></td>
    <td align="center"><sub>The calibrated project in DiscImageStudio</sub></td>
  </tr>
</table>

## Which discs work

| Disc | |
| --- | --- |
| CD-R, DVD-R, DVD+R | Yes |
| CD-RW, DVD-RW, DVD+RW | Yes. Erased first, after asking you |
| BD-R | Experimental. Needs 25 GB of free space while it works |
| BD-RE | Only when blank. Windows can't erase one |
| Dual layer, DVD-RAM, pressed discs | No. DiscTuner tells you before burning anything |

After calibrating a **CD**, run DiscImageStudio's own fine calibration once with a second blank. One value can't be measured on a CD by timing alone.

## Share a calibration

Every calibration is kept under **Calibrations**. **Share** saves it as a small `.disctuner` file, and **Import a file** adds one you were given to DiscImageStudio. Importing never replaces anything you already have.

A calibration belongs to one drive and one kind of disc. Someone else's is a good start if you have the same drive model and the same discs, but do a test burn before you trust it.

<img src="docs/media/calibrations.png" alt="The Calibrations page with a CD-R and a DVD+R calibration">
<p align="center"><sub>Example data.</sub></p>

## Before you spend a disc

- **A calibration can fail after the burn.** The measuring needs a drive that spins at a steady speed and answers low-level commands. DiscTuner tries several read speeds. If none works, the disc is kept as "burned earlier", so you can measure it again without burning another.
- **What has been tried on real discs:** one drive, an HL-DT-ST BDDVDRW UH12NS40, with a CD-R measured by an earlier DiscTuner version and DVD+R measured by disc-probe itself. Version 3 has been tested with simulated drives and discs, not yet with a real burn. Blu-ray has never been burned for real.
- **Other drives:** disc-probe keeps a list of [drives people have reported on](https://github.com/Ashley-QwQ/disc-probe#drives-with-hands-on-reports).
- Burned discs can't be rewritten, and erasing a rewritable disc deletes what's on it. DiscTuner comes [without warranty](LICENSE).

Did it work with your drive? Did it not? [Tell me](https://github.com/Fireball122/DiscTuner/issues/new/choose). Reports from real drives are what this project needs most.

## If something goes wrong

| You see | Do this |
| --- | --- |
| **Connect a disc burner**, but it is connected | Check that it shows up in File Explorer. Try another USB port; slim drives often need more power than a hub gives. |
| **The drive didn't answer** | Close other burning programs, then unplug the drive and plug it back in. |
| **The calibration stopped** | Press **Measure again**. If it stops again, press **Copy log** and [report it](https://github.com/Fireball122/DiscTuner/issues/new/choose). |
| The project isn't in DiscImageStudio's Recent list | Press **Show project** under Calibrations and open that file from DiscImageStudio. |

Your calibrations live in `%LOCALAPPDATA%\DiscTuner`. Uninstalling or updating DiscTuner leaves them alone.

## How it works

DiscTuner runs [disc-probe](https://github.com/Ashley-QwQ/disc-probe) by Ashley-QwQ, which does the hard part. A test pattern fills the disc. Reading it back, the time between sectors shows how far the disc turned, and that gives the radius and spacing of the track to a fraction of a degree. DiscTuner takes care of the burning, the retries and the hand-off: a preset, a ready-made project, and its place in DiscImageStudio's Recent list.

DiscTuner is not affiliated with disc-probe or DiscImageStudio.

## Build it yourself

You need Windows and Python 3.11 or newer. The installer also needs [Inno Setup 6](https://jrsoftware.org/isdl.php).

```bat
git clone https://github.com/Fireball122/DiscTuner
cd DiscTuner
python packaging/build.py runtime
run_disctuner.bat
```

`python packaging/build.py` makes the installer, the portable zip and their checksums in `dist/`. The tests need no drive:

```bat
python -m unittest discover -s tests -t .
ruff check .
```

| Where | What |
| --- | --- |
| `disctuner/calibration.py` | The steps: erase, pattern, burn, reload, measure, install |
| `disctuner/session.py` | What the app is doing right now, as one dictionary the window draws |
| `disctuner/library.py` | Saved calibrations, sharing and importing |
| `disctuner/studio.py`, `project.py` | Finding, downloading and feeding DiscImageStudio |
| `disctuner/web/` | The window: plain HTML, CSS and JavaScript |
| `packaging/` | Installer, launcher and build script |

## License

DiscTuner is [MIT](LICENSE). The download includes disc-probe 1.0.2, unchanged and with its source, in the `runtime` folder. disc-probe is a separate program under GPL-3.0-or-later; its licence and the notices for the libraries it uses are in the same folder.
