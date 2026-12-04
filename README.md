# Instax Link PC

Desktop printing app for Fujifilm Instax Link printers over Bluetooth LE.
Built for the Instax Mini Link (600x800); Square Link and Wide Link are detected
automatically from the printer.

## Install (end users)
- **Windows:** run `InstaxLinkPC-Setup-1.0.0.exe`. No admin rights needed. Options for a
  desktop shortcut and a right-click **Send to → Instax Link PC** entry for photos.
  SmartScreen may warn because the installer is unsigned: click *More info → Run anyway*.
- **Mac:** open `InstaxLinkPC-1.0.0.dmg`, drag the app to Applications. On first launch,
  if macOS blocks it, open System Settings → Privacy & Security → *Open Anyway*.
  Allow Bluetooth access when asked.

## Building the installers
Each installer must be built on its own OS. Two ways:

### A. GitHub (no local setup)
1. Push this folder to a GitHub repository (private is fine).
2. Actions tab → **Build installers** → *Run workflow*.
3. Download the `windows` and `macos` artifacts when it finishes (about 5 minutes).
   Pushing a tag such as `v1.0.0` also publishes both files as a GitHub Release.

### B. Locally
- **Windows:** install Python 3.10+ from python.org, optionally Inno Setup
  (`winget install JRSoftware.InnoSetup`), then double-click `build_windows.bat`.
  Output: `dist\InstaxLinkPC-Setup-1.0.0.exe` plus a portable zip.
- **Mac:** install Python 3.10+ from python.org, then run `sh build_mac.sh`.
  Output: `dist/InstaxLinkPC-1.0.0.dmg`.

To change the version, edit it in `instax.spec`, `installer.iss`, `build_mac.sh`
and `APP_VERSION` in `instax_app.py`.

## Running from source
`Start (Windows).bat` or `./start-mac-linux.sh` create a local venv and launch the app.
Or: `pip install -r requirements.txt` then `python instax_app.py [photo.jpg]`.

## Use
1. Turn the printer on. Close the Fujifilm phone app (or turn off phone Bluetooth); the
   printer accepts one connection at a time.
2. **Scan**: the first printer found connects and shows model, film, battery, print size.
3. **Open…** a photo (JPEG, PNG, TIFF, WebP, HEIC). Drag to reposition, scroll to zoom.
   **Fill** crops to the frame; **Fit** keeps the whole picture with white borders.
4. Adjust brightness / contrast / saturation / sharpness, B&W, auto contrast.
5. **Test mode** uploads everything but skips the print command, so no film is used.
6. **Print**. **Save JPEG…** writes exactly what would be sent.

No pairing in OS Bluetooth settings is needed. Linux requires BlueZ.

## Credits
BLE protocol from the reverse-engineering work in
https://github.com/javl/InstaxBLE (MIT License, (c) 2023 Jasper van Loenen).
Unofficial; not affiliated with Fujifilm.
