# Dashboard format: `easy-ui/v1`

A dashboard is one YAML file in the project's `ui/dashboards/` folder, or in the `dashboards/`
folder of one of the project's apps (see [Dashboards from apps](#dashboards-from-apps)). The file
name is the page address: `ui/dashboards/training.yaml` is the dashboard `training`. Names use
lowercase letters, digits and `-` (up to 41 characters, starting with a letter or digit).

A dashboard is a **view**, not a program. It says which data to read (named SQL queries) and how to
show it (a layout of fixed components). It never contains JavaScript, HTML or CSS, so anyone, or
their AI agent, can rewrite it without risk. Throw it away and write a new one whenever the
questions change.

The quickest way to see the whole vocabulary from the command line is `easy-ui components --json`.
To see what data there is, run `easy-ui tables`.

## The project's settings (`project.toml`)

easy-ui reads `[project]` (`name`, `title`, `version`, `apps`), `[ui]`, and the *names* of
`[tables]` and `[views]` from the project's `project.toml` (**my-easy-software**'s apps contract,
section 1). Everything else in those tables, and `[settings]` and `[storage]`, belongs to
**my-easy-software**. Unknown top-level tables and unknown keys in `[project]` or `[ui]` are errors.

```toml
[project]
name = "fitness"
title = "My fitness"
apps = ["fitness_garmin", "fitness_sleep"]    # the apps, by package name, in order

[tables.days]                                 # a shared table that several apps may write
key = ["date"]
columns = { date = "text", steps = "integer", hours = "real" }

[views.weekly]                                # a view over the shared tables
sql = "SELECT strftime('%Y-%W', date) AS week, sum(steps) AS steps FROM days GROUP BY 1"

[ui]
accent = "#2f6fdf"                            # optional: the project's colour
dashboards = ["overview", "sleep"]            # optional: menu order; the first is the landing page
refresh_after = ["fitness-garmin.sync"]       # optional, for mes: rebuild the data after these jobs
# tables = ["days", "weekly"]                 # optional: fewer tables than the default
# live = "immediate"                          # optional: "off" (the default) or "immediate"
```

**The data.** Dashboards read a copy of the project's shared database,
`<data folder>/<project>.sqlite`, made by `easy-ui data build`. Only these tables reach it
(contract 4.6): each shared table (`[tables]`, in file order; its rows are kept per app in
`<name>__rows`, and dashboards see only the merged view `<name>`), then each `[views]` entry, then
each app's `[ui] tables` (in the order of `apps`). `[ui] tables` in project.toml replaces that
list with some of its names, in its own order.

**The menu.** The names in `dashboards` must exist (a project or app dashboard); the others follow
in the order they were found: each app's dashboards, in the order of `apps`, then the project's
own, by file name. A dashboard with `menu: false` is left out of the menu (it is opened by links),
and the page opens on the first dashboard the menu lists.

**Live changes.** `live` says whether the project's dashboards key may change the dashboards on
the server without a deploy (`easy-ui live`): `"off"` (the default) refuses every such change,
`"immediate"` shows a checked change at once. Any other value is refused
(`config_live_value`). See [Live changes](#live-changes).

Any other setting is refused with the closest correct name, or, for one that belongs elsewhere
(`[jobs.<name>]` in an app's `app.toml`, the app list under `[project] apps`), with where it
goes. A project.toml without `[project] apps` is refused too.

## A complete example

```yaml
spec: easy-ui/v1
title: Training
description: Distance and steps over time.

params:
  since:
    type: date
    label: From
    default: today-90d
  kind:
    type: choice
    label: Kind
    default: all
    options:
      - all
      - {value: run, label: Running}
      - {value: ride, label: Cycling}

queries:
  totals:
    sql: |
      SELECT sum(distance_m) AS distance, count(*) AS days
      FROM days WHERE day >= :since
  daily:
    sql: |
      SELECT day, distance_m AS "Distance", steps AS "Steps"
      FROM days WHERE day >= :since ORDER BY day
  recent:
    sql: |
      SELECT day, kind, distance_m, duration_s,
             duration_s * 1000.0 / nullif(distance_m, 0) AS pace
      FROM activities
      WHERE day >= :since AND (:kind = 'all' OR kind = :kind)
      ORDER BY day DESC

layout:
  - - type: controls
  - - type: stat
      title: Distance
      query: totals
      value: distance
      format: distance
      hint: Everything you walked, ran and rode.
    - type: stat
      title: Active days
      query: totals
      value: days
      format: integer
  - - type: line
      title: Distance per day
      query: daily
      x: day
      y: Distance
      format: distance
    - type: bar
      title: Steps per day
      query: daily
      x: day
      y: [Steps]
      format: integer
  - - type: table
      title: Recent activities
      query: recent
      limit: 20
      columns:
        - {column: day, label: Day, format: date}
        - {column: kind, label: Kind}
        - {column: distance_m, label: Distance, format: distance}
        - {column: duration_s, label: Time, format: duration}
        - {column: pace, label: Pace, format: pace}
  - - type: text
      body: |
        ## How to read this page

        Distance comes from your watch. **Pace** is minutes per kilometre.
        More about it on [the project page](https://example.org/easy-ui).
```

## Top level

| Key | Required | What it is |
|---|---|---|
| `spec` | yes | Exactly `easy-ui/v1`. |
| `title` | yes | The page title (up to 120 characters). |
| `description` | no | One or two sentences (up to 500 characters). |
| `menu` | no | `false` leaves the dashboard out of the menu and the list of dashboards; it is opened by links (a table's `row_link`, see [Pages for one thing](#pages-for-one-thing)). Default `true`. |
| `back` | no | For a page opened by links: the dashboard its "Back to …" link goes to. Not set: the dashboard it was opened from, or else the first one in the menu. |
| `params` | no | The values a viewer can change, by name. |
| `queries` | no | Named read-only SQL queries. Needed by every component except `text` and `controls`. |
| `layout` | yes | A list of rows; each row is a list of 1 to 6 components. |
| `theme` | no | This dashboard's own look: `colors`, `dark`, `fonts`, `type`, `radius`, `density`, `cards`, `chart`, as in `ui/theme.yaml` (see [STYLES.md](STYLES.md)). |
| `app` | no | The app the dashboard belongs to. easy-ui sets it on an app's dashboards when it composes them; written by hand in an app's dashboard it must name that same app, and the project's own dashboards may not have it. |

Any other key is an error. YAML anchors and aliases (`&` / `*`), merge keys (`<<`) and repeated keys
are errors too, so what you read is exactly what runs.

## Params

A param is a value the viewer can change with a control, used in queries as `:name`. Names use
lowercase letters, digits and `_`, start with a letter and are at most 31 characters. Every param
needs a `type` and, except an `id`, a `default`. `label` is optional (default: the name,
capitalised).

| Type | Keys | Value sent to SQL |
|---|---|---|
| `choice` | `type`, `label`, `default`, `options` | One of the option values (text or number). |
| `int` | `type`, `label`, `default`, `min`, `max` | A whole number between `min` and `max`. |
| `date` | `type`, `label`, `default` | Text `YYYY-MM-DD`. |
| `text` | `type`, `label`, `default` | Text up to 200 characters (`""` allowed). |
| `id` | `type`, `label`, `kind`, `max_length`, `choices` | One thing to show (a workout, a night): a whole number (`kind: integer`) or text (`kind: text`, the default), or NULL when none is chosen. |

- **choice** `options` is a list of up to 100 entries, each a value (`30`, `run`) or
  `{value, label}`. The default must be one of the values. YAML reads `yes`, `no`, `on`, `off` as
  true/false, so put such options in quotes: `'no'`.
- **date** `default` is a date (`2026-01-31`), `today`, or `today-<N><unit>` / `today+<N><unit>`
  with unit `d` (days), `w` (weeks), `m` (months, clamped to the end of the month) or `y` (years),
  for example `today-90d`. Relative defaults are worked out each time the page is opened.
- **int** without `min`/`max` accepts any whole number up to ±2^53.
- **id** is the value a page receives from a link (or picks from its list), and has no default:
  without one it is NULL and the page asks to pick one. `kind: integer` takes a whole number (ASCII
  digits, up to ±2^53); `kind: text` takes letters, digits and `.` `_` `:` `-` only, up to
  `max_length` characters (1 to 200, default 64). `choices` names a query of the file whose first
  column holds the values the id may be and whose second column, if any, is what its list shows
  (`SELECT id, day || ' · ' || sport FROM ...`). With `choices`, the control is a list of them, and
  a value that is not among them is "not found": the page says so and its queries run as if none
  had been chosen. The choices query may use the id itself, so the one shown is always in the list:
  `WHERE id = :activity OR id IN (SELECT id FROM activities ORDER BY start DESC LIMIT 30)`.

Values from the browser are checked against the type before any query runs; anything else is
refused with a plain message that does not repeat the value. Params are always **bound**, never
pasted into the SQL, so a value can never change what a query does.

## Queries

```yaml
queries:
  name:
    sql: SELECT ... WHERE day >= :since
```

Rules (checked by `easy-ui validate` and again by the server for every request):

- exactly one statement, starting with `SELECT` or `WITH` (or `VALUES`); a trailing `;` is fine;
- parameters only as `:name`, and every `:name` must be declared under `params`;
- only the tables listed in `project.toml` `[ui] tables` exist (views are copied as tables);
- no `ATTACH`, `PRAGMA` (also not `pragma_*` functions), no writes or schema changes, no
  `sqlite_master`, `dbstat` or extension functions such as `load_extension` or `readfile`;
- text values go in single quotes (`'run'`); double quotes are for names (`"Distance"`);
- at most 10 named parts (`WITH name AS (...)`, `WINDOW name AS (...)`), and a part may not
  take the name of a table or of something SQLite has built in (`sqlite_...`, `pragma_...`,
  `json_each`, `dbstat`, ...);
- one value (a piece of text) may be at most 200 KB, a query may use at most 64 MB of memory and
  return at most 100 columns, and a `LIKE` pattern may be at most 300 characters;
- each query has a time limit (2 seconds by default) and returns at most 20,000 rows (and about
  5 MB; a 3-hour workout second by second fits); beyond that the result is cut and marked
  `truncated`. A query that is still running
  when its time is up is stopped (its worker process is killed), whatever it is doing.

**Where SQL runs.** Every dashboard query runs in a worker process that is killed when its time
is up: the queries the server runs for a page (`POST /api/query`), the checks of
`easy-ui validate`, `easy-ui publish` and the preview, and the queries of `easy-ui export`. Two
things read SQLite files in the easy-ui process itself, with no worker to kill:
`easy-ui data build` (it reads the listed tables and views of the project's file and writes the
new copy; the preview builds its data the same way) and `easy-ui tables` (with `--source` it reads the project's file). Their reading of the
project's file runs read-only, in SQLite's defensive mode with untrusted schema, with the same
64 MB SQLite memory cap the queries have (sorting and temporary results stay in that memory,
never in files) and a time limit (10 minutes for a build, 60 seconds for `easy-ui tables`);
the build's reading also has an authorizer that lets it read only the listed tables and views.
A view that goes past one of these limits stops the command with a plain message, and a build
that stops changes nothing. These commands are run by the project's own account, on its own file.

`WITH RECURSIVE`, window functions, `json_each` / `json_tree` and SQLite's built-in functions all
work. Name result columns the way they should appear on the page: `steps AS "Steps per day"`.
That name is what charts show in their legend.

## Layout and components

`layout` is a list of rows. Each row is a list (note the `- -` for the first component of a row):

```yaml
layout:
  - - type: stat      # row 1, first component
      ...
    - type: stat      # row 1, second component
      ...
  - - type: line      # row 2
      ...
```

**How rows fit the screen.** A row is a list of what belongs together; how many of its components
stand side by side depends on the room there is, from a 320 px phone to an ultrawide screen:

- each kind of component has a smallest comfortable width: a `stat` about 8.5 rem (136 px), a
  chart or a `timeline` 19 rem, a `table` 24 rem, a `text` 18 rem; a row uses the largest of its
  components';
- as many as fit go side by side, in equal shares; when not all fit they are spread over balanced
  lines (six stats: 6 across, 3 + 3 or 2 + 2 + 2; three charts: 3, or 2 + 1), and a shorter last
  line is shared out over its full width;
- a row declared with three components shows three across whenever there is room for three;
- it is measured on the dashboard's own box, so it follows a resized or split window, a zoom and
  a turned phone, never only the screen size;
- inside a component its own width decides: a figure shrinks to fit a narrow tile, a table becomes
  cards below 560 px of its own width, a chart is taller when it is wider (200 px up to 420 px, and
  never more than about two thirds of a short, landscape screen), and controls wrap;
- the page has no largest width: it uses the whole window, with gutters that grow with it; text
  keeps a readable line length (about 66 characters) on its own.

No setting is needed for any of this. A project's stylesheet can still change it (for example
`.eui-row[data-row="3"] { display: grid; grid-template-columns: 1fr; }`).

All components take `type`. Unknown settings are errors; the message lists the allowed ones.

Every component also takes two settings for stylesheets (see [STYLES.md](STYLES.md)):

| Setting | What it is |
|---|---|
| `id` | A stable name: lowercase letters, digits and `-`, starting with a letter (up to 41 characters), unique in the dashboard, not of the form `r1c2`. On the page as `data-id`. Without it the id is `r<row>c<column>`, counted from 0. |
| `class` | One class name or a list of up to 8, for the project's stylesheets to hook on. Same characters as `id`; may not start with `eui-`. |
| `app` | Set by easy-ui on the components an app contributes (its name); on the page as `data-app`, which scopes the app's stylesheets. Written by hand in an app's file it must name that app; the project's own files (`ui/dashboards/`, `ui/sections/`) may not have it. |

A layout item may also be an **anchor**, a place where apps can add sections:

```yaml
layout:
  - - type: controls
  - anchor: activity          # sections "after:activity" go here
  - - type: table
      ...
```

An anchor holds only `anchor:` and a name (lowercase letters, digits and `-`), each name once per
file. It draws nothing; a dashboard read on its own ignores its anchors.

### `stat`

One big number from the **first row** of a query.

| Setting | Required | Meaning |
|---|---|---|
| `title` | yes | Heading. |
| `query` | yes | A query name. |
| `value` | yes | Column holding the number. |
| `format` | no | A format (see below). |
| `delta` | no | Column holding a change to show next to the value. |
| `delta_format` | no | Format for the delta (default: same as `format`). |
| `better` | no | `higher` or `lower`: which way of the delta is good news. A good change is drawn in the accent colour, a bad one in a muted red. Not set: neutral grey (a change is not always good or bad). |
| `hint` | no | Short explanation under the number (up to 500 characters). |
| `note` | no | Column holding a short text shown under the figure (first row), such as a status ("Normal for you"). |
| `hide_empty` | no | `true` leaves the stat out of the page while its query has no rows or its value is NULL, instead of showing `—`. |

A value that is not a number (with format `date` or `datetime`, or text) is shown smaller than
numbers, so a date never outweighs the figures next to it.

### `line`, `area`

A line chart (or with the area under each line filled).

| Setting | Required | Meaning |
|---|---|---|
| `title` | yes | Heading. |
| `query` | yes | A query name. |
| `x` | yes | Column for the horizontal axis (a date, a time or a category). |
| `y` | yes | A column, or a list of up to 8 columns, one series each. |
| `format` | no | Format for the y values. |
| `unit` | no | Short unit, e.g. `bpm` (up to 12 characters): written once above the axis and after values in the readout and table. |
| `step` | no | The gap between the lines across the chart, in the query's own numbers (for `distance` in metres, `5000` is a line every 5 km). Default: round steps from the values (0, 20 km, 40 km; 0, 30 min, 1 h). A step that would draw more than 40 lines is ignored. |
| `readout` | no | The value in the chart's heading: `latest` (default: the newest point on a date axis, or the one under the pointer), `pointer` (only while pointing at the chart) or `none`. |
| `partial` | no | A period still in progress (this week so far): `last` (the last row) or a column that is true (`1`) for such rows. Drawn with a dashed line into an open point; the readout and the table say "so far". |
| `band` | no | A shaded band behind the first series, such as a personal usual range: `{low: <column>, high: <column>}`, optionally `label:` (up to 40 characters; default "Usual range"). The readout, the legend and the table show it. Where either edge is NULL the band has a gap. |
| `reference` | no | A thin dashed line across the chart, such as a goal or an average: a number (`reference: 150`), `{value: <number>}` or `{column: <column>}` (that column's value in the first row that has one, so the query can work it out), optionally `label:` (up to 40 characters). It is always inside the axis, written at the right end and in the legend. |
| `dashed` | no | Some of the `y` columns, drawn as dashed lines (a 7-day average or a forecast beside the measured values): one column or a list. Each must be one of `y`. |
| `hide_empty` | no | `true` leaves the chart out of the page while its query has no rows or nothing to draw, instead of saying so; the rest of its row closes up. |
| `zoom` | no | `false` keeps the chart from being zoomed. Default `true` (see [Zooming](#zooming)). |

Points are spaced one per row. When `x` holds plain dates (`YYYY-MM-DD`) in rising order that are
a regular daily or weekly series, a missing date leaves a gap in the line (the chart adds the
missing dates as empty points; the table shows only the query's rows). A value alone between
gaps is drawn as a dot. Lines are straight between points. When `x` holds times
(`YYYY-MM-DD HH:MM[:SS]`, or a time of day `HH:MM[:SS]`), the axis is labelled by the finest round
step that fits: seconds, minutes, quarters of an hour, hours, or days for a longer span. A series
of more than 1,200 points is thinned to what the chart's width can show (keeping its peaks and
dips), so a workout second by second stays quick to draw and to zoom.

#### Zooming

A line, area or bar chart, and a timeline, can be zoomed along its horizontal axis and moved along
it while zoomed. No setting is needed; `zoom: false` switches it off, and a chart with fewer than 8
points (a timeline with fewer than 8 spans) offers none.

- With a mouse: drag across the chart to zoom to that part; Shift and drag to move; Ctrl or Cmd
  with the scroll wheel (or a trackpad pinch) zooms where the pointer is; Shift with the wheel
  moves. A plain scroll wheel always scrolls the page.
- On a touch screen: pinch to zoom; while zoomed, drag sideways with one or two fingers to move.
  Scrolling the page up and down over a chart works as anywhere else.
- Double-click (double-tap) or the **Reset zoom** button, which is shown only while the chart is
  zoomed and reached with the keyboard like any button, shows the whole chart again.

The value axis fits the part in view, the labels of a time or date axis get finer as you zoom in (a
day of heart rate zoomed to twenty minutes is labelled by the minute), and the heading's readout,
the legend's values and the hover card follow the part in view. A zoom belongs to the open page:
a reload, a picture (`easy-ui screenshot`) and a shared copy show the whole chart. "View as table"
always lists every value.

```yaml
- type: bar
  title: Distance per week
  query: weekly
  x: week
  y: Distance
  format: distance
  step: 10000        # a line every 10 km
  partial: last      # this week is not over yet
```

### `bar`

Same settings as `line` except `band` and `dashed`, plus:

| Setting | Required | Meaning |
|---|---|---|
| `stacked` | no | `true` stacks the series on top of each other (the hover card shows the total). Default `false`. |
| `colors_by` | no | A column whose values give each bar its colour (often `x` itself), one colour per value in the order they first appear, listed in the legend. Only with one `y` column. |

A `partial` bar is drawn lighter, with a dashed edge.

```yaml
- type: line
  title: Resting heart rate
  query: heart            # SELECT day, resting_hr AS "Resting heart rate", lo, hi FROM ...
  x: day
  y: Resting heart rate
  unit: bpm
  band: {low: lo, high: hi}
- type: line
  title: Steps
  query: steps            # SELECT day, steps AS "Steps", avg7 AS "7-day average", 10000 AS goal ...
  x: day
  y: [Steps, 7-day average]
  dashed: [7-day average]
  format: integer
  reference: {column: goal, label: Step goal}
- type: bar
  title: Distance by kind
  query: by_kind
  x: kind
  y: Distance
  format: distance
  colors_by: kind
```

### `timeline`

Spans of time in categories along a time axis, one lane per category: sleep stages over a night,
workouts over a fortnight.

| Setting | Required | Meaning |
|---|---|---|
| `title` | yes | Heading. |
| `query` | yes | A query name. |
| `start` | yes | Column with when each span starts: text `YYYY-MM-DD HH:MM[:SS]` (or with `T`), read as written with no time-zone conversion, or seconds since 1970-01-01 UTC. |
| `end` | yes | Column with when each span ends, written like `start`. Rows whose end is not after their start are left out. |
| `category` | yes | Column naming each span's category; lanes and the legend show the names as the query returns them. |
| `order` | no | The categories from the top lane down (1 to 12 names), which also sets their colours (`--eui-chart-1`, `-2`, ...). Listed categories keep their lane even on a night without them; others follow in the order they first appear. |
| `hide_empty` | no | As for charts. |
| `zoom` | no | As for charts: `false` keeps it from being zoomed. |

The heading shows, for a period of up to a day, its length and its first and last time
("7 h 32 min · 23:10–06:42"); for a longer one, the time of all its spans together. Pointing at a
span shows its category, times and length. The legend gives each category's total time. "View as
table" lists every span.

```yaml
- type: timeline
  title: Last night
  query: stages           # SELECT start, until, stage FROM sleep_stages WHERE night = ...
  start: start
  end: until
  category: stage
  order: [awake, rem, light, deep]
```

### `table`

| Setting | Required | Meaning |
|---|---|---|
| `title` | yes | Heading. |
| `query` | yes | A query name. |
| `columns` | no | Which columns to show, in order: a column name, or `{column, label, format, link}`. Default: all. |
| `limit` | no | Show at most this many rows (1 to 5000). |
| `phone` | no | When the table's own width is 560 px or less (a phone, or a narrow column on a larger screen): `cards` (default: each row as a small card, the first column as its heading, then one "label  value" line per column) or `scroll` (the table as it is, scrolled sideways). |
| `row_link` | no | Each row opens another dashboard: `{dashboard: <name>, set: {<control>: <column>}}`, the control values of that dashboard taken from the row's columns (which need not be shown). |
| `hide_empty` | no | `true` leaves the table out of the page while its query has no rows. |

A column's `link:` (same form as `row_link`) makes only that column's values links. A table has
`row_link` or column links, not both. A row whose link value is NULL has no link. See
[Pages for one thing](#pages-for-one-thing).

### `text`

| Setting | Required | Meaning |
|---|---|---|
| `title` | no | Heading. |
| `body` | yes | Text in the markdown subset below (up to 10,000 characters). |

The markdown subset: paragraphs (separated by a blank line), headings `#` to `####`, `**bold**`,
`*italic*` or `_italic_`, lists with `-` or `1.`, and links `[text](https://...)`. Links must use
`https://`; anything else is a validation error. A backslash shows a character literally (`\*`).
Everything else, including HTML, is shown as plain text.

### `controls`

The inputs for the params.

| Setting | Required | Meaning |
|---|---|---|
| `title` | no | Heading. |
| `params` | no | Which params to show, in order. Default: all. |

Params without a control on the page keep their default; validation warns about them.

## Pages for one thing

A dashboard can show one thing in detail (a workout, a night) and be opened from a row of another
dashboard's table. The detail page has an `id` param, is left out of the menu, and each row of the
list links to it with the row's id:

```yaml
# workouts.yaml: the list
queries:
  recent:
    sql: SELECT id AS activity_id, date, sport, duration_s FROM activities ORDER BY start DESC
layout:
  - - type: table
      title: Recent workouts
      query: recent
      row_link: {dashboard: workout, set: {activity: activity_id}}
      columns:
        - {column: date, label: Date, format: date}
        - {column: sport, label: Sport}
        - {column: duration_s, label: Time, format: duration}
```

```yaml
# workout.yaml: one workout
spec: easy-ui/v1
title: Workout
menu: false                    # opened from Workouts, not from the menu
back: workouts
params:
  activity:
    type: id
    kind: integer
    label: Workout
    choices: recent_workouts   # the list to pick from when the page is opened on its own
queries:
  recent_workouts:
    sql: |
      SELECT id, date || ' · ' || sport FROM activities
      WHERE id = :activity OR id IN (SELECT id FROM activities ORDER BY start DESC LIMIT 30)
      ORDER BY start DESC
  heart:
    sql: SELECT at, hr AS "Heart rate" FROM samples WHERE activity_id = :activity ORDER BY at
  zones:
    sql: |
      SELECT zone, count(*) AS "Time" FROM samples WHERE activity_id = :activity GROUP BY zone ORDER BY zone
layout:
  - - type: controls
  - - type: line
      title: Heart rate
      query: heart
      x: at
      y: Heart rate
      unit: bpm
  - - type: bar
      title: Time in each zone
      query: zones
      x: zone
      y: Time
      format: duration
      colors_by: zone
```

- **The address.** A row's link is an ordinary link to `#/d/workout?activity=123`, in the same
  form as any dashboard with control values: back and forward, reload, opening in a new tab and
  sending the address to another signed-in device all work. The address holds only the
  dashboard's name and the values the link sets.
- **The row.** The whole row (or card, on a phone) is the link. The keyboard and screen readers
  meet one link per row, the first cell's, named with the row's first value and the page it opens.
- **The id.** It is checked like every control value, in the page and again by the server: its
  kind, its length, its characters and, with `choices`, that it is one of them. It reaches the
  queries only as a bound parameter.
- **None chosen, or not found.** A page without an id, or with one that is not there, says so in a
  short note ("No workout chosen", "Workout not found") with its list to pick from and a link back;
  the parts that show the workout wait out of sight until one is chosen.
- **The way back.** A page with `menu: false` shows "Back to …" above its title: to `back:`, or the
  dashboard it was opened from (with that dashboard's control values), or the first one in the menu.
- **Names.** A link names a dashboard by its name in the project, whichever file it comes from (the
  project's `ui/dashboards/` or an app's `dashboards/`); `easy-ui dashboards` lists them.

`easy-ui validate` (and `publish`, and the preview) checks that every link's dashboard exists, that
each control it sets is one of that dashboard's params, that each column it reads is one the query
returns, and that `back:` names a dashboard. A shared copy (`easy-ui export`) holds one set of
control values per dashboard, so its tables have no links.

## Formats

| Name | Input | Example |
|---|---|---|
| `number` | number | `1234.5` → `1,234.5` (at most 2 decimals) |
| `integer` | number | `1234.5` → `1,235` |
| `decimal1` | number | `12` → `12.0` |
| `percent` | a fraction | `0.256` → `25.6%` |
| `duration` | seconds | `25620` → `7 h 07 min`, `720` → `12 min`, `65` → `1 min 05 s`, `5` → `5 s` (to the minute from one hour on; never looks like a time of day) |
| `distance` | metres | `850` → `850 m`, `12345` → `12.35 km` |
| `date` | `YYYY-MM-DD…` text or Unix seconds | `2026-03-14` → `14 Mar 2026` |
| `datetime` | `YYYY-MM-DD HH:MM…` text or Unix seconds | `2026-03-14T07:05:09Z` → `14 Mar 2026 07:05` |
| `pace` | seconds per km | `312` → `5:12 /km` |
| `clock` | seconds after midnight, or text with a time | `83400` → `23:10`, `90000` → `01:00`, `"2026-03-14 06:42"` → `06:42` (a time of day on a 24-hour clock, to the minute; numbers wrap around the day, so a bedtime after midnight can be written past 24 h to average it with earlier ones) |

A missing value (NULL) always shows as `—`. Without a format, numbers use `number` and text is
shown unchanged. Text given to a numeric format is shown unchanged unless it is plain numeric text.
Rounding is half away from zero; a value that rounds to zero has no minus sign. `,` groups
thousands and `.` is the decimal point. The exact contract, with examples the
browser renderer is tested against, is `easyui.formats.FORMATS`.

## Checking a dashboard

`easy-ui validate` checks every file in `ui/dashboards/` (or the files you name). When dashboard
data has been built (`easy-ui data build`) it also runs each query with the default values to
check the tables and every column a component names, also in a file that has other mistakes, so
one round shows them all. `easy-ui publish` (and the preview) also runs each query with every
choice option, each int param's `min` and `max`, and an empty and a 200-character text for each
text param, so a query that is too slow or fails for another control value is usually caught
before anyone sees it (one that is slow only for one particular text is still stopped at its
time limit). Each problem says where it is and what
to do:

```json
{
  "file": "ui/dashboards/training.yaml",
  "line": 31,
  "where": "layout[1][0].querry",
  "place": "row 2, first component (stat), setting querry",
  "problem": "\"querry\" is not a setting of a stat.",
  "allowed": ["type", "title", "query", "value", "format", "delta", "delta_format", "hint"],
  "did_you_mean": "query",
  "hint": "Remove it or use one of the allowed settings.",
  "level": "error"
}
```

`where` is a path into the file: `layout[1][0]` is the first component of the second row;
`place` says the same in words, and is what the text output shows. A link to a dashboard or a
control that does not exist is reported in the file the link is in, with the closest name. A
mistake in a query's SQL
points at the line of the file where the unknown name appears, with the closest column name.
Warnings (`"level": "warning"`) point at things that work but are probably not meant: a query no
component uses, a param no query uses, params without a control.

In a composed dashboard each problem names the file it is in: a mistake in an app's section says
`apps/<package>/dashboards/<file>.yaml` (or `<package> (installed)/...` for an installed app),
its line, and a `place` such as `section "walks", row 1, first component (bar), setting y`.

## Dashboards from apps

A project's apps (see `[project] apps`) can bring dashboards, sections for other dashboards, and
a look. easy-ui finds each app's folder in `apps.lock.json` (written by `mes apps sync`), or,
when that file does not exist, at `apps/<package>/` in the project. The list is checked against
project.toml:

- When it is out of date only because project.toml changed (the file's hash, or the packages
  `[project] apps` lists or their order) and every package `[project] apps` lists has an
  `apps/<package>/app.toml` inside the project folder, easy-ui reads exactly those apps from
  there, in that order (as if there were no list), and prints a one-line note on stderr ending
  in "run: mes apps sync". Nothing outside the project folder is read in that case.
- Otherwise a stale list is refused with "Run: mes apps sync": a damaged list, a list for another
  project, a listed path that does not match, or a project.toml change when some app is
  installed outside the project.

It reads every file of an app from the open app folder, never through a link, never outside
it, and never more than a set size.

An app's `app.toml` says what it brings (easy-ui reads `[app] name` and `title`,
`[data] tables`, and `[ui]`):

```toml
[ui]
dashboards = ["walks"]                       # dashboards/walks.yaml
tables = ["walks_log"]                       # some of [data] tables, for dashboards to read

[ui.contributes.overview]
sections = "dashboards/overview-walks.yaml"  # sections for the dashboard "overview"
```

**Sections** are rows an app adds to another dashboard (the project's or another app's):

```yaml
spec: easy-ui/sections-v1
sections:
  - id: walks                    # unique in the dashboard
    position: after:activity     # start, end, or after:<anchor>
    queries:                     # names start with the app's table prefix (walks_)
      walks_per_week:
        sql: SELECT strftime('%Y-%W', date) AS week, sum(km) AS "Walked km" FROM walks_log GROUP BY 1
    layout:
      - - type: bar
          title: Walking per week
          query: walks_per_week
          x: week
          y: Walked km
```

A file holds up to 10 sections; each has up to 10 queries and 10 rows. Sections read the
dashboard's params but cannot declare their own, and their query names may not clash with the
dashboard's. Sections at the same place keep the order of `apps`. A section after an anchor the
dashboard does not have goes to the end, with a warning; sections for a dashboard that does not
exist are left out, with a warning.

**The project has the last word.** `ui/dashboards/<name>.yaml` replaces an app's dashboard of
that name (it keeps the app's place in the menu). `ui/sections/<app>.<dashboard>.yaml`, with the
app's name, replaces that app's sections in that dashboard; with `sections: []` it removes them.
Two apps with a dashboard of the same name are an error until the project adds its own.

**The look.** An app's `styles/*.css`, `assets/` and `themes/*.yaml` are checked like the
project's (see [STYLES.md](STYLES.md)). Its stylesheets apply only to what it contributes:
easy-ui rewrites each selector `S` to `:where([data-app="<app>"]) S, S:where([data-app="<app>"])`
and loads them before the project's, which therefore win.

`easy-ui dashboards` lists the apps, every dashboard and section with the file it came from, and
what overrides what (`--json` for agents). `easy-ui compose` prints the composition as JSON
(`{"dashboards": [{"slug", "from", "replaces", "sections": [{"app", "id", "file", "placed"}]}],
"order", "warnings"}`), and `easy-ui compose --out DIR` writes the composed files. Validate,
preview (which reloads when an app's file changes), publish, export and screenshot all work on
the composed dashboards; a published version keeps the composed files, the file and app each
piece came from, and the project's own files.

## Live changes

On a server, a dashboards key can replace the project's own dashboard files (`dashboards/`,
`sections/`, `theme.yaml`, `styles/`, `assets/`) with a *live layer*, when `[ui] live` is
`"immediate"` ([LIVE.md](LIVE.md) has the whole of it). The live layer is a complete set of those
files, in the same format as this page describes, composed with the apps exactly as the project's
own files are. It passes every check of [Checking a dashboard](#checking-a-dashboard) against the
current data, and three more: a `.woff2` font or an SVG picture must be one the release already
has, every `https://` link goes to a host the release already links to, and the query checks of
one change take at most 60 seconds. It cannot change `project.toml`, so it cannot add a table.

Each published version records the layer it shows in its manifest:
`"layer": {"kind": "repo" | "live", "revision", "release", "by", "published_at"}`, where `by` is
the dashboards key's name for a live change. The page learns it from `GET /api/rev` (signed in
only; it does not count as use):

```json
{"rev": "<changes with the data, the dashboards or their look>", "version": 23,
 "layer": {"kind": "live", "by": "coach-laptop", "published_at": "2026-12-01T09:14:03Z"}}
```

`version` and `layer` are `null` when nothing is published and in a preview. While `layer.kind` is
`"live"` the page's top bar shows "Live edit · coach-laptop · 1 Dec 09:14".

## Compiled form (what the browser receives)

The server sends `GET /api/dashboards/{slug}` as the compiled form. It contains no SQL: only
params (with defaults worked out), which params each query uses, the components with every
setting present (`null` when not set; `class` is a list or `null`), and `theme`: the dashboard's
own look as checked custom properties, `{"both": {...}, "light": {...}, "dark": {...}}`, or
`null`. Text is sent as a tree of blocks for the renderer to turn
into DOM nodes; it never contains HTML.

```json
{
  "spec": "easy-ui/v1",
  "slug": "training",
  "title": "Training",
  "description": "Distance and steps over time.",
  "menu": true,
  "back": null,
  "params": [
    {"name": "since", "type": "date", "label": "From", "default": "2026-08-18", "default_rule": "today-90d"},
    {"name": "kind", "type": "choice", "label": "Kind", "default": "all",
     "options": [{"value": "all", "label": "all"}, {"value": "run", "label": "Running"}]},
    {"name": "min_km", "type": "int", "label": "At least (km)", "default": 0, "min": 0, "max": 200},
    {"name": "search", "type": "text", "label": "Search", "default": "", "max_length": 200}
  ],
  "queries": {
    "totals": {"params": ["since"]},
    "daily": {"params": ["since"]}
  },
  "layout": [
    [{"id": "r0c0", "type": "controls", "title": null, "params": ["since", "kind", "min_km", "search"]}],
    [
      {"id": "r1c0", "type": "stat", "title": "Distance", "query": "totals", "value": "distance",
       "format": "distance", "delta": null, "delta_format": null, "better": null,
       "hint": "Everything you walked, ran and rode.", "note": null, "hide_empty": false},
      {"id": "r1c1", "type": "line", "title": "Distance per day", "query": "daily", "x": "day",
       "y": ["Distance"], "format": "distance", "unit": null, "step": null, "readout": "latest",
       "partial": null, "band": {"low": "usual_low", "high": "usual_high", "label": null},
       "reference": {"value": 5000, "column": null, "label": "Goal"}, "dashed": null, "hide_empty": false,
       "zoom": true},
      {"id": "r1c2", "type": "bar", "title": "Steps", "query": "daily", "x": "day",
       "y": ["Steps"], "format": "integer", "unit": null, "stacked": false, "step": null,
       "readout": "latest", "partial": null, "reference": null, "colors_by": null, "hide_empty": false,
       "zoom": true}
    ],
    [
      {"id": "r2c0", "type": "table", "title": "Recent", "query": "daily", "limit": 20,
       "columns": [{"column": "day", "label": "Day", "format": "date", "link": null},
                   {"column": "Distance", "label": "Distance", "format": null, "link": null}], "phone": "cards",
       "row_link": null},
      {"id": "r2c1", "type": "text", "title": null, "blocks": [
        {"t": "h", "level": 2, "c": [{"t": "text", "v": "How to read this page"}]},
        {"t": "p", "c": [
          {"t": "text", "v": "Pace is "},
          {"t": "b", "c": [{"t": "text", "v": "minutes"}]},
          {"t": "text", "v": " per km. See "},
          {"t": "a", "href": "https://example.org/easy-ui", "c": [{"t": "text", "v": "the project page"}]}
        ]},
        {"t": "ul", "items": [[{"t": "text", "v": "one"}], [{"t": "i", "c": [{"t": "text", "v": "two"}]}]]}
      ]}
    ]
  ]
}
```

Block nodes: `{"t": "h", "level": 1-4, "c": [inline]}`, `{"t": "p", "c": [inline]}`,
`{"t": "ul" | "ol", "items": [[inline], ...]}`. Inline nodes: `{"t": "text", "v": "..."}`,
`{"t": "b", "c": [inline]}`, `{"t": "i", "c": [inline]}`,
`{"t": "a", "href": "https://...", "c": [inline]}`.

Every component in `layout` also has `"class"` (a list or `null`), left out of the example
above for brevity. A dashboard with `theme:` sends, for example,
`"theme": {"both": {"--eui-chart-line-width": "3"}, "light": {"--eui-accent": "#a2451d"}, "dark": {}}`.

`table.columns` is `null` when every column should be shown in query order; each column has
`"link"` (`null`, or `{"dashboard", "set"}`), and a table has `"row_link"` in the same form. Every
chart and timeline has `"zoom"` (`true` or `false`). An `id` param is sent as `{"name", "type": "id",
"label", "default": null, "kind", "max_length", "choices"}`, and the dashboard has `"menu"` (`true` or
`false`) and `"back"` (a dashboard's name, or `null`). `controls.params` is always a list. Every component, and the dashboard, also has `"app"`: the name of the app it came
from, or `null` for the project's own.

### Running queries

`POST /api/query` with `{"dashboard": "training", "queries": ["totals", "daily"], "params":
{"since": "2026-01-01"}}` returns:

```json
{"results": {
  "totals": {"columns": ["distance", "days"], "rows": [[194174.9, 30]], "truncated": false},
  "daily": {"columns": ["day", "Distance", "Steps"], "rows": [["2026-04-01", 6120.5, 8161]], "truncated": false}
}}
```

Params left out use their default. Only queries named in a **published** dashboard can run.
When an `id` with `choices` is not among them, the answer also has `"unknown": ["<param>"]` and the
queries ran with that id as NULL.
Binary values and non-finite numbers come back as `null`. A query that fails gives
`{"error": {"code", "message", "hint"}}` in its own slot. Each query may run for 2 seconds, and
all the queries of one request share 4 seconds, so one slow page cannot hold up the others.

## Signed-in browsers and apps

Every browser and app signed in to a project's dashboards is a session in the sign-in folder.
The owner sees them in the page's Sign-in settings under "Signed in on" and removes one there.
`easy-ui sessions` is the same list from the command line, for an agent or for an owner who
cannot sign in; on a server it runs as the account that runs the dashboards (the owner of the
sign-in folder), like `easy-ui passkeys`:

```sh
easy-ui sessions [--json]                 # {"sessions": [{"id", "how", "device", "created", "seen"}]}
easy-ui sessions remove ID [--json]       # {"removed": true, "id": ID}; exit 3 when no session has that id
easy-ui sessions remove --all [--json]    # {"removed": N}: every browser and app must sign in again
```

```json
{"sessions": [
  {"id": "3f9a0c1d2b4e5f60", "how": "passkey", "device": "Browser", "created": 1796112000, "seen": 1796198400},
  {"id": "a1b2c3d4e5f60718", "how": "password", "device": "Browser", "created": 1795939200, "seen": 1795942800}
]}
```

- `id`: the first 16 hex characters of the session's stored hash. It names a session and cannot
  be used to sign in.
- `how`: `passkey`, `password`, `recovery` (a recovery code), `preview` (a preview link), `app`
  (the iPhone app), or `null`.
- `device`: a label the server chooses from how the session was made, never text from a request:
  `Browser`, `iPhone app` or `Preview on this computer`.
- `created`, `seen`: when it signed in and when it was last used, in whole seconds since 1970
  (UTC). "Last used" is written at most once a minute.

The list holds the live sessions only, most recently used first. A session ends after 7 days
without use or 30 days in any case, and at most 50 are kept. An unknown id answers
`{"error": {"code": "unknown_session", "message", "hint"}}` with exit code 3; giving both an id
and `--all`, or neither, is a usage error (exit code 2). `easy-ui set-password` also signs out
every browser and app.

The page uses two endpoints, both for a signed-in browser:

- `GET /api/signin` (the sign-in settings) has `"sessions"`: the same list, each with
  `"current": true` for the browser asking.
- `POST /api/sessions/remove` with `{"id": "...", "confirm": ...}` signs one out. Like the other
  sign-in changes, it needs a sign-in within the last 10 minutes (`sign_in_again` otherwise) and,
  when this browser signed in with the password or a recovery code and a passkey is saved,
  `confirm`: a fresh assertion from one of the saved passkeys. It answers
  `{"removed": ID, "signed_in": true}` with the settings, or `"signed_in": false` (and clears the
  cookie) when the browser removed its own session; an id that is not listed answers 404
  `unknown_session`.

## The iPhone app's sign-in

The "Dashboards" iPhone app ([IOS.md](IOS.md)) signs in with a one-time code that a fresh browser
sign-in hands to it (OAuth 2.0 for native apps with PKCE S256). Two endpoints serve it; both
follow the same-origin rule of every `POST`:

- `POST /api/app/grant` with `{"challenge", "state", "client": "ios"}`, from the page at
  `/app-sign-in` after the person taps Allow. It needs a session made at most 120 seconds ago
  with a passkey, the password or a recovery code (403 `sign_in_again` otherwise; 400 `bad_link`
  for a `challenge` that is not 43 base64url characters or a `state` that is not 16 to 64). It
  answers `{"redirect": "easyui-shell://signed-in?code=<code>&state=<state>"}`, ends the session
  that granted it and clears its cookie. The code is single use, valid 60 seconds and kept only in
  memory, as its SHA-256.
- `POST /api/app/token` with `{"code", "verifier"}` and no session. The code is burnt at once,
  whatever follows. It answers the same session cookie a browser sign-in gets, and
  `{"max_age": 2592000, "app": {"name", "title", "accent"}}` (`max_age`: the longest a session lasts,
  in seconds); 400 `bad_code` (unknown, used or
  expired, all the same) or 400 `bad_verifier`.

The session it makes has `how` `app` and `device` `iPhone app`, at most two are kept, and it is
view only: every route that needs a recent sign-in refuses it at any age with `sign_in_again`.
