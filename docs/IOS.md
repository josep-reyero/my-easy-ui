# The Dashboards iPhone app

"Dashboards" is one small iPhone app for every project the owner lists. It opens each project's
dashboards full screen, exactly as the page shows them in a browser, behind Face ID. The owner's
Mac builds it with Xcode and puts it on the owner's own iPhone with a free Apple account: no App
Store, no paid developer account, no server of its own. The home-screen web app (README, "On your
phone") does the same without Xcode and keeps working when the app does not.

The app's code ships inside easy-ui (`src/easyui/ios_app/`, a SwiftUI project for Xcode 16 or
later). It holds no project, no team and no bundle id: `easy-ui ios init` copies it into a folder
on the Mac and writes the owner's bundle id and team only there.

## What the owner sees

1. Open "Dashboards": Face ID (once signed in), then the list of projects, or straight into the
   only one.
2. A project opens its dashboards full screen. Pull down to refresh; the page's own menu switches
   dashboards. A change published on the server shows within a minute, as in a browser.
3. Away for more than 5 minutes, the app locks ("Dashboards is locked", Unlock) and drops the open
   page with its cookie. In the app switcher it shows a plain cover, never the numbers.
4. Tailscale off: "Your dashboards are on your private network. Open the Tailscale app and switch
   it on, then come back." with Try again. Server down: "The dashboard server is not answering
   right now." The app also tries again by itself when it comes back to the front.
5. Signed out or expired: "Sign in to My fitness", Sign in, the system sign-in sheet with the
   passkey, then "Let the iPhone app show My fitness on this phone?" Allow, and back in the
   dashboards. This happens at least every 30 days.
6. Two days before the app's weekly expiry, a line under the project list: "This app needs
   renewing from your Mac by Thursday. Unlock your iPhone near your Mac, or ask your agent."

Inside the app the page's sign-in screen is one button, Sign in, which opens the app's own sign-in
sheet (passkeys work there, not in the app's page). The header's Sign-in link opens the
dashboards in Safari, where passkeys and the password are managed; Sign out stays in the app.

## What a free Apple account allows

| Limit | What it means here |
| --- | --- |
| An app signed by a free account stops opening **7 days** after it was built | `easy-ui ios install` builds, signs and installs it again over the old one (same bundle id, data and sign-in kept); the app warns two days ahead |
| The first signing on a Mac shows a macOS window asking for the Mac password ("codesign wants to use key ...") | the owner types it once and presses **Always Allow** |
| At most 3 such apps on one iPhone, 10 app ids a week, 3 devices | one app for every project, one bundle id kept for good |
| No push notifications, Associated Domains, iCloud or App Attest | the app has none of these; the project list is set on the Mac |
| **Developer Mode** must be on (iOS 16 and later); the switch appears after a first install attempt | owner step, once (with a restart) |
| The iPhone must **trust the developer** once | owner step, once |
| Xcode must be signed in to the owner's Apple account | owner step, once; Xcode may ask again months later (`doctor` says so) |
| The first pairing needs a cable, "Trust This Computer" and the passcode; later installs work over the same Wi-Fi | installs need the iPhone unlocked on the home Wi-Fi or on the cable |

A paid account would lift the weekly expiry and allow installs over the air; nothing in the app
needs one.

## The owner's steps, once (about 20 minutes)

The agent runs `easy-ui ios doctor` before each step and does not move on while a step still
fails. Nothing here needs the Terminal.

1. **Apple account in Xcode.** "Open Xcode, choose Xcode > Settings > Accounts, press +, choose
   Apple Account and sign in. This lets this Mac put our own app on your iPhone; it costs
   nothing."
2. **Cable and Trust.** "Connect your iPhone to the Mac with a cable, unlock it, tap Trust, then
   enter your iPhone passcode."
3. **Mac password for signing.** The agent runs `easy-ui ios init`,
   `easy-ui ios projects add --origin <origin>` and `easy-ui ios install --launch`. "A window on
   this Mac asks for your Mac password ("codesign wants to use key ..."). Type it and press Always
   Allow."
4. **Developer Mode.** The install stops with `developer_mode`. "On the iPhone: Settings > Privacy
   & Security > Developer Mode > On, then Restart, then Turn On and enter your passcode. This
   switch is what lets an app that is not from the App Store run; it stays on."
5. **Trust the developer.** The next install stops with `developer_trusted`. "On the iPhone:
   Settings > General > VPN & Device Management > Apple Development > Trust. The iPhone needs
   internet for this."

Then the agent installs again with `--launch`; the owner signs in once in the app (passkey,
Allow) and lets the app use Face ID. Owner typed: the Apple account sign-in, the iPhone passcode
and the Mac password once; everything else is taps on system screens.

Each week, or when the app says it needs renewing, the agent runs `easy-ui ios install` and the
owner keeps the iPhone unlocked near the Mac. `easy-ui ios status` gives `days_left`.

## The `easy-ui ios` command

Runs on the owner's Mac as the owner, never on a server (anywhere else: exit 5, `not_macos`).
`--json` everywhere, never a prompt; a step only the owner can do is exit 6 with the exact words
to say in `hint`. No command runs `sudo`.

```sh
easy-ui ios doctor   [--device UDID]
easy-ui ios init     [--dir DIR] [--bundle-id ID] [--team ID] [--display-name NAME]
easy-ui ios projects [list] | add --origin URL [--title T] | remove --origin URL
easy-ui ios build    [--device UDID | --simulator]
easy-ui ios install  [--device UDID] [--no-build] [--launch]
easy-ui ios status
easy-ui ios test
```

**doctor** checks everything the app needs and answers `{"ok", "device", "items": [{"id",
"title", "status": "ok | fail | warn", "why", "fix", "needs_human"}]}`. Items: `macos` (14.5 or
later), `xcode` (16 or later), `xcode_selected`, `xcode_license`, `ios_platform`,
`apple_account` (a warning, not a failure, before the first signed build: a free account's
certificate appears only then), `codesign_access`, `team`, `device_paired`, `developer_mode`,
`device_reachable`, `developer_trusted`, `app_installed`, `profile_expiry` (a warning under two
days left). Exit 0 when nothing fails, 6 when a failing item needs the owner, else 1.

**init** makes or updates the app's Xcode project in a folder of this Mac (default
`~/Library/Application Support/easy-ui/ios`): the template's files are copied over, the owner's
bundle id, team, display name ("Dashboards" unless given) and version go into `Local.xcconfig`,
and the icon is drawn. The folder must be inside the owner's home (`outside_home`), not inside a
git work tree (`inside_repo`, so `Local.xcconfig` cannot be committed by accident), and empty or
made by easy-ui (`dir_not_ours`). The bundle id is picked once and kept for good. The team, when
not given, is read from this Mac's development certificate; before there is one, the first build
fills it in; when this Mac knows several teams, exit 6 `several_teams` lists them. Answer:
`{"dir", "bundle_id", "team", "display_name", "template", "written", "kept", "removed"}`.

**projects** lists, adds and removes the projects the app shows, by the dashboards' address
(`https://` and a host name only: no path, port other than 443, or user part). `add` checks that
the address answers like an easy-ui dashboard server and takes its title and accent from there;
when it does not answer, the project is still added with `"reachable": false` and a hint (a wrong
name, or Tailscale off on this Mac). At most 20 projects. The list reaches the iPhone with the
next install.

**build** writes the project list into the app and runs `xcodebuild` with automatic signing for
the iPhone (`--simulator`: unsigned, no account needed). Answer: `{"app_path", "bundle_id",
"version", "build", "profile_expires", "device", "log"}`. It stops after 15 minutes. Failures,
each with its own code: exit 6 for what the owner must do (`apple_account`, `codesign_access`,
`device_not_registered`, `app_id_limit`: wait, and do not change the bundle id;
`bundle_id_taken`: pick another prefix); exit 75 `device_not_connected`; exit 1
`compile_failed` (with `problems`: file, line, message), `build_timeout` or `build_failed`, with
the last 40 lines of the log and its path. The full logs are in `<dir>/build/logs/` (the last ten).

**install** builds (unless `--no-build`), installs the app on the iPhone with `devicectl` and,
with `--launch`, opens it. Answer: `{"installed", "skipped", "renewed", "device", "bundle_id",
"version", "build", "profile_expires", "launched"}`. Exit 6 `developer_mode` or
`developer_trusted` (with the exact Settings path), exit 75 `device_locked`, `device_unreachable`
("Unlock your iPhone and keep it on the same Wi-Fi as this Mac.") or `busy` (one install at a
time). The state file is written only after `devicectl` reported success, so `status` never
claims an install that did not happen.

**status** answers `{"configured", "dir", "bundle_id", "device", "installed_version",
"profile_expires", "days_left", "template_current", "projects"}`.

**test** runs the app's own Swift tests with `xcodebuild test` on the first available simulator:
no signing, no account, no iPhone. Answer: `{"ok", "passed", "failed": [{"test", "message"}],
"simulator", "log"}`; exit 1 when a test fails, 5 `no_simulator` when Xcode has no iOS simulator.

Every program (`xcodebuild`, `xcrun`, `security`) runs through one runner, in its own process
group, with a time limit; easy-ui's tests replace it with a fake, so they never build, sign or
install anything.

Files on the Mac, never in a repository:

- `~/.config/easy-ui/ios.toml`: `dir`, `bundle_id`, `team`, `display_name`, `device` and
  `[[projects]]` (`origin`, `title`, `accent`), written only by these commands.
- `~/.config/easy-ui/ios-state.json`: the last install (`installed_at`, `device`, `bundle_id`,
  `version`, `build`, `profile_expires`, `template`).
- `~/.config/easy-ui/ios-last.json`: how the last build, install and launch ended (for `doctor`).
- `<dir>/Local.xcconfig`, `<dir>/.easyui-ios.json` (the template's SHA-256 and easy-ui's version)
  and `<dir>/build/`.

## What needs another install, and what does not

| Change | How | Another install? |
| --- | --- | --- |
| Dashboards, charts, queries, texts, controls | edit, `easy-ui validate`, publish (or a live change) | no: the page picks it up within a minute |
| Colours, fonts, stylesheets, theme | `ui/theme.yaml`, `ui/styles/`, publish | no |
| Add or remove a project | `easy-ui ios projects add` or `remove`, then `easy-ui ios install` | yes |
| The app's name or bundle id | `easy-ui ios init --display-name ...`, then install | yes |
| The app's own code | `src/easyui/ios_app/`, then `easy-ui ios init` and install | yes |

## Signing the app in

The app signs in the way native apps do with OAuth 2.0 (RFC 8252) and PKCE S256 (RFC 7636); the
server side is `easyui.applink` and two routes:

1. The app makes a `verifier` (32 random bytes), its `challenge` and a `state`, and opens
   `<origin>/app-sign-in?challenge=...&state=...&client=ios` in a throwaway system sheet. That
   page always asks for a sign-in, even when the browser is signed in already, then asks Allow or
   Cancel. A link without a well-formed challenge and state says "This link is not complete.
   Start again from the app." and signs nothing in.
2. Allow sends `POST /api/app/grant`. The server needs a session made at most 120 seconds ago with
   a passkey, the password or a recovery code (else 403 `sign_in_again`), keeps only the SHA-256
   of a one-time code (32 random bytes, valid 60 seconds, single use, at most 20 waiting, in
   memory only), ends the sheet's own session, and sends the sheet back to the app with the code.
   The address it sends back to is fixed in the server.
3. The app sends `POST /api/app/token {"code", "verifier"}` with the dashboards' `Origin`. The
   server burns the code at once (any failure burns it too), checks the verifier against the
   challenge in constant time, and answers with the same session cookie a browser gets, plus
   `{"max_age", "app": {"name", "title", "accent"}}`. Wrong, used and expired codes all answer
   400 `bad_code`; a wrong verifier 400 `bad_verifier`.

An app session is **view only** (`how = "app"`, device "iPhone app"): it reads dashboards and
signs itself out; every change to how signing in works refuses it at any age with
`sign_in_again` ("Open your dashboards in Safari to change how you sign in."). It lasts like a
browser's (7 days without use, 30 days in any case), at most two are kept (one phone, one spare),
and it is listed and removed under Sign-in, "Signed in on", like any browser.

The app keeps the cookie line in the iPhone's Keychain behind Face ID (only on this device, not in
backups) and turns it into a cookie with the system's own parser, so the page's scripts can never
read it. It deletes it on sign-out, on a 401 from the server, and when the project leaves the
list.

## Why it is safe

- **No way in from outside.** The app registers no link scheme (`CFBundleURLTypes`) and no
  JavaScript bridge (`WKScriptMessageHandler`), so no web page, message or other app can open or
  drive it. Its sign-in callback is accepted only by the sheet it opened itself, with a matching
  `state`.
- **Only the project's own address.** The project list comes only from the app's built-in
  `Projects.json` (https and a host name only); the server never sends addresses or rules. Inside
  the app only the open project's origin loads; any other `https` link opens in Safari, and
  everything else is refused. The web view is not a browser: no downloads, no camera or microphone,
  no pop-up windows, nothing kept on disk.
- **The same server.** The app reads the same signed-in dashboards as a browser, through the same
  Content-Security-Policy; the two app routes add no write path and no account on the server.
- **A lost phone.** Remove it from the private network in the Tailscale admin console, remove its
  "iPhone app" line under Sign-in, "Signed in on" (or `easy-ui sessions remove --all` on the
  server), and mark it as lost in Find My; see README, "On your phone".
