# Changelog

## 3.0.0

DiscTuner is now a normal Windows app. Download it, run it, calibrate.

- **An installer.** Python, Git and disc-probe no longer have to be set up by hand. There's a portable zip too.
- **A new window.** It notices drives and discs by itself, draws the burn on a to-scale disc, and shows every measured point as it arrives.
- **Straight into DiscImageStudio.** The calibrated project goes to the top of the Recent list, and one button opens the program. If it's missing, DiscTuner downloads it and checks it.
- **Calibrations page.** See, share, import and remove calibrations. Ones made with earlier versions are listed too.
- **No more wasted discs after a failed measurement.** The burned disc can be measured again, even after a restart, and DiscTuner tries more read speeds by itself.
- **Practice run.** See the whole process with a simulated disc, without a drive.
- The PC stays awake while a disc is being burned or measured.

If you used 2.x: install 3.0.0 and delete the old folder. Your calibrations carry over.

## 2.2.2

- The last version that needed Python and `setup.bat`.
