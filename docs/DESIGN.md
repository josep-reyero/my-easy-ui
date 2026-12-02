# Visual language

The dashboard page is something a person opens every morning to see how things are going. It
should feel like a calm, well-set almanac of their own numbers: quiet chrome, big honest figures,
charts without decoration.

**Colour.** A cool, misty neutral base with one accent, the project's own (`[ui] accent` in
`project.toml`). The accent tints the page very slightly, so every app feels like itself, and it marks
the few things that matter: the current page, the main data series, links, focus rings. Light and
dark follow the system setting. Neutrals are hex tokens in `style.css` (`--base-*`). `theme.js`
mixes in the accent in OKLab and nudges it until text reaches 4.5:1 contrast and chart marks reach
3:1, whatever colour the app picks. Further chart series turn around the hue circle at the same
calm lightness. Errors use one muted red. Nothing else is coloured.

**Type.** System fonts only. Page and section headings use a book serif (Iowan Old Style, then
Palatino and its look-alikes). Everything else uses the system sans. Numbers are the main thing on
the page: stats are large, light and tabular, with the unit set smaller beside them (`849.15 km`).
Labels are sentence case and never all caps. A date or a word in a stat is set smaller than a
number. Times are 24-hour ("Checked 16:03"), like the English dates ("4 May 2026").

**Changes.** The small change under a stat is neutral grey: a rise is not always good news. When
the dashboard says which way is good (`better: higher | lower`), a good change takes the accent
colour and a bad one the muted red, and screen readers hear "up (better)" or "down (worse)".

**Layout.** The page uses the whole width it is given, from a 320 px phone to an ultrawide screen,
with gutters that grow with it (and room for a phone's rounded corners), and generous space between
rows. A row's components share its width evenly: as many side by side as fit at their smallest
comfortable width (about 8.5 rem for a number, 19 rem for a chart, 24 rem for a table), spread over
balanced lines when they do not all fit (six numbers go six, three and three, or two, two and two;
three charts go three, or two and one as wide as the line). This follows the dashboard's own box,
not the screen, so it holds in a split window, after a zoom and on a turned phone. Inside a
component, its own width decides: a figure shrinks to fit a narrow tile, a table becomes cards, a
chart grows taller. When the menu's links do not fit across, they fold into one button that names
the current page and opens them as a list. The page
opens on the first dashboard of the project's order (`[ui] dashboards`), also in a shared copy; with more than six dashboards the menu ends with "All", which lists
every dashboard with its description (the list is at `#/all` for any number). A page about one
thing (one workout), opened from a table's row, is not in the menu; a small "‹ Back to Workouts"
link in the accent colour sits above its title. Stats
sit straight on the page under a hairline. Charts and tables sit on slightly raised panels with no
shadow. Text is plain prose, at most 66 characters wide, however wide the page.

<p>
<img src="screenshots/layout-phone.png" alt="The demo's overview on a 390 px phone: two numbers per line, charts full width" width="195">
<img src="screenshots/layout-laptop.png" alt="The same page on a 1440 px laptop: three numbers across, two charts side by side" width="560">
</p>
<p><img src="screenshots/layout-wide.png" alt="The same page on a 2560 px screen: the rows use the whole width" width="960"></p>

**Charts.** Drawn as SVG, so they are as sharp as the text at every pixel density and zoom level,
and their labels use the page's fonts with figures of equal width. Quiet axes: no tick marks, a
baseline only under bars, three to five faint gridlines (fewer on a short chart), small grey
labels, and round steps for times and distances (0, 30 min, 1 h; 0, 20 km, 40 km), or the
dashboard's own `step:`. The value axis leaves a little room above the highest value (and below
the lowest on a line), so a line never runs along the edge; bars and areas start from zero. One
short form per axis (15k, 10k, 5k, 0). A chart's `unit` (bpm) is written once above the axis
rather than on every label. Dates are labelled on natural boundaries, the finest that fits
without crowding: days, Mondays, every other Monday, the first of each month, quarters or years,
with the year where a chart crosses one. Lines are 2 px with round joins, straight between
points (no smoothing that would invent values), with no dots until the pointer is on them; a
missing day leaves a gap instead of a line across it, and a value alone between gaps gets a dot.
Areas fade from the line down. Bars have rounded tops (only the top of a stack), comfortable gaps
and a largest width, so four categories on a wide screen are not slabs. A band (a usual range)
is a soft fill behind a line, a reference (a goal) a thin dashed line with its label on the
panel's colour. On a date axis a readout in the chart heading shows the latest value, and
while the pointer moves it shows the value under it; on a category axis ("run", "walk") it only
shows the value under the pointer, because no category is "the latest". `readout: pointer`
keeps the heading empty until the pointer is on the chart, `readout: none` leaves it out. A
period still in progress (`partial:`, this week so far) is drawn lighter (bars) or with a dashed
line into an open point, and its readout says "so far", so a short week does not look like a
bad one. With
several series, a small legend carries the values (a short line for lines, a square for bars, a
dash for a dashed series), and a small card beside the pointer, in the panel's colour, corner and
shadow, lists the date and every value (with the total of a stack). A chart with nothing to
draw keeps its place, with faint gridlines behind a short note. A timeline gives each category
its own lane, and its legend says how long each one lasted. Every chart can switch to a table
("View as table", newest first), which also serves screen readers.

**Zoom.** A chart with enough points (eight or more) can be looked at more closely along its
horizontal axis: drag across it with a mouse, pinch on a touch screen or a trackpad, or hold Ctrl
or Cmd and turn the wheel; a plain wheel and an up-and-down swipe always scroll the page. The part
being dragged across shows as a soft band of the accent colour with hairline edges. While zoomed, a
small "Reset zoom" pill in the panel's colour sits at the chart's top right, and a quiet line under
the chart says how to go on (Shift-drag or a sideways swipe moves along; a double click or double
tap shows it all). The value axis fits what is in view, time labels get finer (hours, then
quarters, minutes and seconds), and the readout and legend show the latest point in view. Nothing
else changes: no slider, no toolbar, and a picture or a reload shows the whole chart.

<p><img src="screenshots/chart-zoomed.png" alt="A heart rate chart zoomed to a quarter of an hour: minute labels, the Reset zoom pill at the top right, and the hint under the chart" width="800"></p>

**States.** Loading keeps the space with a soft placeholder that only fades in when loading takes a
moment. On later loads the old content stays and dims. Empty and error states say what happened
and what to do, in the component's own space. "No data yet" is only for a query without
controls; when controls narrow it down, it says "Nothing matches these settings" and offers to
reset them. "Checked" only moves when a load worked; when the server does not answer, the page
says so. A data problem that affects the whole page shows
once, as a note at the top. While the person is away, the page says it is paused instead of
checking again and again.

**Motion and access.** One short draw-in animation for charts (under 0.4 s, only the first time;
a resize or a new theme redraws at once), nothing else moves on its own, and reduced motion
switches it off. Focus is always visible. In a narrow component (a phone, or half of a tablet), each table row becomes a small
card: the first column as its heading, then one "label  value" line per column, with no sideways
scrolling (`phone: scroll` keeps the table, which then scrolls sideways inside its panel with a
fade on the right edge while more columns are off to the side; so do wide tables on larger
screens).

**Rows that open a page.** In a table whose rows open another dashboard, the first value of each
row is in the accent colour and the whole row (or card) lightens under the pointer and when it has
the keyboard's focus; a click anywhere on it opens the page, and opening it in a new tab works as
for any link. The keyboard meets one link per row. A page about one thing with nothing chosen, or a
link to one that is not there, says so in a soft note ("No workout chosen", "Workout not found")
with its list to pick from and the way back; the parts that would show it wait out of sight.

<p><img src="screenshots/activity-detail.png" alt="The demo's page for one activity, opened from a row of Activities: the back link, the activity list, five numbers, the heart rate second by second and the time in each zone" width="640"></p>

**Preview.** A preview (`easy-ui preview`) says "Preview – not published" where Sign out would be
(it has no password to sign back in with), and checks for saved changes every 1.5 seconds.
Radio buttons and selects are native controls, and links in text open in a new tab, which is
announced to screen readers.

**Sign-in.** The passkey button comes first and is the main action; the password form sits
under "or" as a quieter second choice, and "Use a recovery code" is a small link. When the
password is switched off, only the passkey and the recovery code remain. After the first
password sign-in the page offers, once, to add a passkey. "Sign-in" in the header opens the
settings: passkeys (name, when added, when last used, remove in two steps), the password switch,
and recovery codes, shown once in a monospaced grid with Copy and "I have saved them". Under
them, "Signed in on" lists every browser and app signed in, one line each in the same form as
the passkeys: its name ("This browser", "This app", "Browser", "iPhone app"), then how it signed
in, when it was added and when it was last used ("signed in with a passkey · added 1 Dec · last
used today"). Every line but this browser's has Remove, in two steps ("Sign it out?" with "Remove"
and "Keep"); a quiet line says that Sign out at the top ends this browser's own sign-in. Changing
any of these asks for a sign-in within the last ten minutes. When the page signed in with the
password or a recovery code and a passkey is saved, every change, adding a passkey too, first asks
the device for one of the saved passkeys; a passkey added since that sign-in cannot confirm it,
and the page says to sign in with it instead. Before any password is set, the page shows no form:
it says that nobody can sign in yet, and that the owner sets the password by typing
`easy-ui set-password` in a terminal on the computer that runs the dashboards.

**Live edit.** While the version shown comes from a live change made on the server (see
[LIVE.md](LIVE.md)), the top bar carries a small pill at its end, just before Sign-in and Sign out (or the
preview badge): "Live edit · coach-laptop · 1 Dec 09:14", the key that made it and when it was published
(with the year when it is not this year). It is dark amber text on pale cream with an amber edge
(light amber on dark brown in dark mode), in the system sans at a fixed size, cut with an
ellipsis on a narrow phone. Its colours and font are written as they are, never taken from the
accent, the theme or a custom property, so it looks the same on every project and no stylesheet
can restyle, hide or cover it. When the page sees another version it redraws and the pill
follows; nothing pops up and nothing makes a sound. The project's own dashboards show no pill,
and the sign-in screen and the sign-in settings never show it.

**In the iPhone app.** The "Dashboards" app ([IOS.md](IOS.md)) shows the same page, full screen.
Its own screens are plain system screens: the project list (or straight into the only project),
"Dashboards is locked" with Unlock after 5 minutes away, a plain cover in the app switcher, the
not-connected screen with Try again, and "Sign in to My fitness" with Sign in. Inside the app the
page's sign-in screen is the project's title, "Sign in to see your dashboards." and one Sign in
button, with the quiet line "The app opens a sign-in window where your passkey or password
works."; Sign-in in the header opens the dashboards in Safari (screen readers hear "opens in
Safari"), and the sign-in settings say "The iPhone app shows your dashboards, but cannot change
how you sign in." with the way to Safari. The app's sign-in window (`/app-sign-in`) is the
ordinary sign-in screen, always, then "Let the iPhone app in?": "Let the iPhone app show *My
fitness* on this phone? It stays signed in for up to 30 days, and you can remove it any time
under Sign-in.", with Allow as the main button and Cancel beside it. After Allow it says "Going
back to the app…" and offers "Back to the app" in case the phone waits for a tap; Cancel says
"Nothing was shared". A link that is not whole says "This link is not complete." and "Start
again from the app." and offers no sign-in.

**Behind a proxy.** The page is opened from other devices through a proxy on the same computer,
such as `tailscale serve --bg --https=443 unix:/run/mes/<project>-web.sock`. A proxy that forwards
to a local (unix) socket names the socket in `Host` (`localhost`) and the address the browser used
in `X-Forwarded-Host`, so on a local socket, and only there, easy-ui takes the request's address
from that single header (a repeated or malformed one is refused) and checks it against the
configured `--origin` exactly as it checks `Host` over TCP; over TCP `X-Forwarded-Host` is never
read. Whoever can connect to the socket is trusted to state the host, so keep the socket
owner-only: the systemd socket is root's with mode 0600 (only the proxy, which runs as root, can
connect), and `easy-ui serve --socket PATH` makes it owner-only and refuses a folder other
accounts can write to. A proxy given the socket must set `X-Forwarded-Host` itself (or drop the
browser's), as `tailscale serve` does. Whether the page is on https still comes only from the
configured origin, never from `X-Forwarded-Proto`.

**Home screen.** On a phone the dashboards go on the home screen as an app of their own. Its
icon is easy-ui's mark, the three rising bars, in white on a full square of the project's accent
(the published theme's accent when it has one); the phone rounds the corners itself, so the
square has none, and the bars are plain rectangles with no smoothing. On an accent too light for
white (under 3:1) the bars take the dark text colour. The icon Android crops to a circle keeps
the bars inside its central safe zone. Under the icon is the project's title, cut at a word to
twelve characters. Opened from there the page fills the screen: the bar around it takes the
page's own colour, light or dark as the phone is set, and the top bar clears the status bar and
the camera cut-out. Once, in Safari on an iPhone or iPad, after signing in and before the
dashboards are on the home screen, a quiet note on a raised panel with an accent edge says "Put
your dashboards on your Home Screen: tap Share, then Add to Home Screen." with a "Got it" button;
it does not come back. When the page cannot reach the dashboards it says which of three things
happened, each with Try again: "This phone is offline." ("Connect to Wi-Fi or mobile data, then
try again."), "Your dashboards cannot be reached right now." (they are only on the private
network: open the Tailscale app and check that it is connected), or "The dashboard server is
not answering right now." (the network is up, the server machine is not). It also tries again by
itself when the phone is back online or the app is opened again, so the owner rarely has to tap.

**Shared copy.** A copy made by `easy-ui export` says "Shared copy · 16 Nov 2026" where Sign out
would be. Its controls are shown as plain values ("From 1 Jan 2026 · Group by Week") with a note
that the copy shows the numbers for these settings, since it holds no others. A locked copy
opened without its key says so and how to get the whole link, never showing an empty page.
Pictures from `easy-ui screenshot` look like the live page (no badge, real inputs).
