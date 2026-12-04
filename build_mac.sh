#!/bin/sh
# Builds dist/InstaxLinkPC-x.y.z.dmg containing "Instax Link PC.app".
# Requires Python 3.10+ from python.org (includes Tk). Homebrew Python also
# works if `brew install python-tk` is installed.
set -e
cd "$(dirname "$0")"
VERSION=1.0.0
APP="Instax Link PC"

[ -d .build-venv ] || python3 -m venv .build-venv
. .build-venv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt pyinstaller

pyinstaller --noconfirm --clean instax.spec

# Ad-hoc sign so Apple Silicon will launch it (no Developer ID needed)
codesign --force --deep --sign - "dist/$APP.app"

STAGE=$(mktemp -d)
cp -R "dist/$APP.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "dist/InstaxLinkPC-$VERSION.dmg"
hdiutil create -volname "$APP" -srcfolder "$STAGE" -ov -format UDZO "dist/InstaxLinkPC-$VERSION.dmg"
rm -rf "$STAGE"

echo
echo "Done: dist/InstaxLinkPC-$VERSION.dmg"
