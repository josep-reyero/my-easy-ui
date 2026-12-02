Anonymised recordings and a stand-in app template for `tests/test_ios_cli.py`.

- `template/`: a tiny stand-in for `src/easyui/ios_app/` (the tests point `easyui.ios.TEMPLATE_DIR` at it).
- `devicectl-*.json`: answers in the shape `xcrun devicectl ... --json-output FILE` writes.
- `simctl-devices.json`: `xcrun simctl list devices available --json`.
- `embedded-profile.plist`: a provisioning profile as `security cms -D -i` prints it.
- `xcodebuild-*.log`: excerpts of `xcodebuild` logs.
- `xcode-defaults.plist`: `defaults export com.apple.dt.Xcode -` with two teams.
- `security-find-identity.txt`: `security find-identity -v -p codesigning`.

Every id, name, team and path in them is made up.
