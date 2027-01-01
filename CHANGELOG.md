# Changelog

All notable changes to the ComfortZone II controller are recorded here, newest first: the latest version is at the top, and older changes sit below newer ones, including the days and items inside a release.

## Versioning

Versions are `MAJOR.MINOR`.

- **Minor** goes up for small adjustments and bug fixes (`3.0` to `3.1`).
- **Major** goes up for big feature updates (`3.1` to `4.0`) and resets minor to 0.

The current version lives in one place, `app/VERSION`. It is shown at the bottom of the sidebar (at the bottom of the page on narrow screens) and is included in `/api/status` as `version`. Every change that ships updates three things together: `app/VERSION`, a new entry at the top of this file, and a note in the README if behaviour changed. A test fails if `app/VERSION` and the newest entry here disagree.

Each entry groups changes under **Added**, **Changed** and **Fixed**.

---

## [3.23] - 2027-01-01

### Fixed
- **"Needs attention" no longer flags zones that are switched Out.** A zone set to Out is left alone by the panel on purpose, so it drifts from its setpoints and its vents stay shut. The "not reaching its setpoint" and "vents closed" checks now skip those zones, clear anything already raised for them, and start their timers again when the zone is switched back.

---

## [3.22] - 2026-12-27

### Added
- **Search the help.** A box at the top of the help page stays in place as you scroll and searches every word of the guide, including tables and the list of metrics, not just the headings. It filters as you type, ranks the best matches first, highlights the hits in the page, and narrows the contents list to the sections that match. Press `/` to jump to it, the arrow keys and Enter to open a result, Esc to close it.

### Changed
- **A shorter contents list.** The left-hand contents list is now a set of collapsible groups. It only opens the group you are reading, marks the section you are in, and scrolls on its own when it is taller than the window, so every entry can be reached. Entries that were filed under the wrong tab (colour schemes, appearance, version, credits, outdoor source) are regrouped.
- **On a phone** the contents list is behind a **Contents** button next to the search box instead of sitting above the guide.

### Fixed
- Long code samples on the help page no longer make the page wider than a phone screen.

---

## [3.21] - 2026-12-27

### Added
- **Prometheus metrics for Grafana.** The controller now serves `/metrics` in Prometheus's text format: panel status, outdoor temperature, humidity, mode, equipment, each zone's temperature, setpoints, vents and flags, equipment run-time counters, filter hours, items needing attention, room sensors, who is home, the forecast and weather rules. It is always on, needs no setting, uses the same login as the rest of the app (Basic or Bearer), and reads only the saved copy of the panel's state, so a scrape never touches the panel.
- **Grafana dashboard.** `docs/grafana/czii-dashboard.json` can be imported into Grafana.
- A new section in the help page (Prometheus and Grafana) lists every metric and shows a scrape configuration.

---

## [3.20] - 2026-12-27

### Added
- **Mock panel.** Set the container setting `MOCK_ONLY=true` and the controller uses a pretend panel instead of the real one. No hardware, serial adapter or `CZ2_CONNECT` is needed, so anyone can try the whole app, and developers can see how it reacts to any reading. It is off unless the value is exactly `true`; otherwise the `/api/mock` addresses return 404 and nothing about it is shown.
- **Mock panel window.** A **Mock panel** link under the version number (at the bottom of the page on a phone) opens a window with every value a real panel reports: system mode, running mode and fan, ALL, outdoor temperature (or no sensor), humidity, air handler temperature, equipment (compressor, fan, reversing valve, backup heat), the panel clock, and for each zone the temperature, heat and cool setpoints, vents, hold, temporary and out. Changes apply at once and the page follows. The window also shows the last commands the app sent, and has a Reset button.
- **Problems to test.** Make the panel stop answering (the panel-lost warning appears after three missed reads), reject every command, or take a long time over each one.
- **Simulation.** On by default: rooms drift toward the outdoor temperature, a zone outside its setpoints calls for heat or cooling, the equipment runs (backup heat in E Heat or when far below the setpoint) and the room moves back. A speed setting runs the house faster than real time. Turn it off to hold every value exactly where you set it.
- The pretend panel keeps its state, history and values in a `mock` folder inside the data folder, so it never mixes with a real installation's data. In mock mode writes are on unless `READ_ONLY` is set, and no login is required to start.

---

## [3.19] - 2026-12-26

### Changed
- **Documentation screenshots refreshed** for the newer features: the history charts (one colored line and band per zone, and a new picture of the hover highlighting), the PNG and HTML chart exports, the phone views (zones folded to one line), and the changelog. The README text describes the zone picker, the hover and the folded phone view. The app itself is unchanged.

---

## [3.18] - 2026-12-26

### Added
- **Several zones on the history chart.** The Zone dropdown on the History tab is now a row of colored buttons, one per zone. Switch any mix of zones on or off, or use All and None. Every zone starts on, and the choice is remembered on the device. Each zone has its own color: a solid line for its room temperature and a tinted band of the same color for its heat to cool setpoints.
- **Hover shows what is under the pointer.** Moving the pointer over the chart emphasizes the zones whose band contains that point or whose line passes near it, fades the rest, and lists them under the chart with each zone's temperature and setpoints. A crosshair shows the temperature at the pointer.

### Changed
- **Exports follow the selected zones.** The "This zone" group of the Export menu becomes "Selected zones" when more than one zone is on the chart. The PNG, SVG and HTML exports show the selected zones and a color legend. `/api/history/export` accepts a list such as `zone=1,3`.
- **Room sensor lines** are drawn only when exactly one zone is on the chart.

---

## [3.17] - 2026-12-26

### Added
- **Folding zones on phones.** On a narrow screen (600 pixels or less) each zone starts folded to one line showing its name, the current temperature, the heat and cool setpoints, the vents and whether it is heating or cooling, so all four zones fit on one screen. Tap a zone to open it and tap again to fold it. Zones you opened stay open through the automatic refreshes and start folded again on the next page load. Wider screens are unchanged. There is a `?` tip and a help section for it.

---

## [3.16] - 2026-12-26

Preparation for listing the app in Unraid's Community Applications. The app itself is unchanged.

### Added
- **`ca_profile.xml`** at the repo root, the maintainer profile Community Applications requires.
- **Search terms** in the template (`ExtraSearchTerms`) so people find it by "thermostat", "hvac", "carrier" and similar.

### Changed
- **The Unraid template moved** from `unraid/` to `templates/`. The old raw URL stops working, so anyone who installed the template by `wget` should fetch the new one (the README has it). Templates already saved in Unraid keep working.
- **Time zone default is UTC** instead of `America/Chicago`, so a new install does not assume a location.
- **Removed the template's "Requires" note** that told people to build the image by hand. The published image is pulled automatically.

---

## [3.15] - 2026-12-26

A logo for the project, used everywhere the app shows an icon.

### Added
- **Project logo**: a glossy orange-and-blue split circle with "CZII" in white. The lettering is converted to outlines, so the SVG needs no font. It is in the repo under `docs/logo/` (`logo.svg`, `icon-512.png` and a 1280×640 `social-preview.png` for the GitHub repository card) and shown at the top of the README.
- **App icons**: PNG icons (192, 512, a maskable 512 and an Apple touch icon) next to the SVG, so installing the app to a phone home screen shows the logo instead of a generic tile. The web manifest and the page headers list them.

### Changed
- **The Unraid template icon** is the new logo, hosted in this repo, instead of a borrowed Home Assistant icon.
- **The app icon and favicon** (`/assets/icon.svg`) are the new logo.

---

## [3.14] - 2026-12-26

A small release that only changes how the project is built. The app itself is the same as 3.13.

### Changed
- **GitHub Actions upgraded** through Dependabot, with CI passing on each: `actions/checkout` 4 to 7, `actions/setup-node` 4 to 7, `docker/setup-qemu-action` 3 to 4, `docker/login-action` 3 to 4 and `docker/build-push-action` 6 to 7. This release is the first image published with them.

---

## [3.13] - 2026-12-26

### Security
- **Updated the web server and libraries to fixed versions.** GitHub's dependency scan reported open advisories for the pinned versions: Waitress 3.0.0 (a critical request-processing race with HTTP pipelining, and a high-severity denial of service, both fixed in 3.0.1) and Flask 3.0.3 (low severity, fixed in 3.1.3). Now pinned: Waitress 3.0.2, Flask 3.1.3, PyYAML 6.0.5 and paho-mqtt 2.2.0. All tests pass on them. Waitress is the server inside the container, so rebuild and recreate the container to get the fix.

---

## [3.12] - 2026-12-26

### Changed
- **The Unraid template installs the published image** (`ghcr.io/therealgill/comfortzone-ii-controller`) and now carries its support, project and template links. It was renamed to `unraid/czii-controller.xml`. The README's Unraid steps download it with one command and no longer need the source folder or a local build. Building the image yourself is still described.
- The Compose example mentions the published image, and the README's update steps cover both ways of running it.

---

## [3.11] - 2026-12-26

### Added
- **Release workflow** (`.github/workflows/release.yml`): pushing a version tag such as `v3.10` runs the tests and the image build, then publishes a multi-architecture (amd64 and arm64) image to GitHub's container registry, tagged with the version and `latest`, and creates a GitHub release with that version's changelog entry as its notes. The tag must match `app/VERSION`, and a version still marked Unreleased is refused.
- `scripts/release_notes.py` prints one version's changelog entry.

---

## [3.10] - 2026-12-26

Preparing the repository for GitHub.

### Added
- **Continuous integration** (`.github/workflows/ci.yml`): every push to `main` and every pull request runs the tests (Python 3.11 and node) and builds the Docker image, which also checks that the cz2 retry patch still applies.
- **Dependabot** (`.github/dependabot.yml`): weekly pull requests for the pinned Python packages, the Debian base image and the GitHub Actions versions.
- **`SECURITY.md`**: how to report a vulnerability privately, what is and is not in scope, and a checklist for running the controller safely.
- **Issue forms** for bugs and feature requests. The bug form reminds people to remove passwords, tokens and coordinates before pasting logs.

---

## [3.9] - 2026-12-26

Housekeeping before the project is published.

### Changed
- **The repository is now just the controller.** The project lives at the repository root (it used to be in a `hvac-cz2/` folder), with the Unraid template in `unraid/`.
- **The Android companion app was removed from the repository**, including its source, its plan and its license notes. The controller's API (`/api/presence`, `/api/widget`, `API_TOKEN`) is unchanged and works with Home Assistant, shortcuts and any other client. Entries below that mention the app are kept as history.
- The README says plainly that this is an independent project, not made or endorsed by Carrier.

---

## [3.8] - 2026-12-26

### Added
- **Color schemes** (System > Appearance > Color scheme): 16 palettes in the style of popular editor themes. Dark: Dark+, Monokai, Dracula, One Dark, Nord, GitHub Dark, Tokyo Night, Gruvbox Dark, Solarized Dark, Night Owl, High Contrast. Light: Light+, Solarized Light, GitHub Light, Gruvbox Light, Quiet Light.
  - Applies to the app, the help page and the changelog page, and is saved on the device. Default keeps the app's own colors and the header's dark switch (which is greyed out while a scheme is chosen, because each scheme is either dark or light).
  - Works with temperature shading and holiday and season themes. With shading on, a schemed page uses lighter tints and brighter text. Every scheme is tested for readable text, also on the strongest tints.
  - The palettes live in `/assets/schemes.css` and `/assets/schemes.js`, which every page loads before drawing, so there is no flash of the wrong colors.

---

## [3.7] - 2026-12-26

### Fixed
- **The health checks crashed on every poll whenever a zone was more than 2° from its setpoint.** The panel reports vent positions as text (`"60"`), and the "vents closed while calling" check compared that with a number. The error was logged and the checks after it (panel clock, equipment cycling, filter reminder, alerts) did not run. Vent positions are now read as numbers, and a value that is not a number is ignored.

---

## [3.6] - 2026-12-26

### Added
- **`APP_TITLE` container setting** (an Unraid template variable) changes the "Home comfort" name in the header, browser tab, help page, changelog page and installed-app name. Up to 40 characters, default unchanged.

---

## [3.5] - 2026-12-26

### Changed
- The copyright holder in `LICENSE` is now Matthew Gill.

---

## [3.4] - 2026-12-26

Licensing and credits.

### Added
- **MIT `LICENSE`** for the original code (`hvac-cz2/` and `czii-android/`). MIT matches cz2, the project this one depends on most, and is compatible with every other dependency.
- **`THIRD_PARTY_NOTICES.md`**: credit and license for cz2 (with its full MIT text), the Python packages, Perl modules, Barlow fonts, Open-Meteo, and the Android libraries. Both files ship in the container image.
- **Credit for [cz2](https://github.com/ronisaacson/cz2) by Ron Isaacson** in both READMEs, the Dockerfile, the controller's source, the Unraid template, the Android README and a new "Credits and licenses" section in `/docs`. The credit also passes on cz2's own note about the CZII_to_MQTT protocol research.
- **Open-Meteo attribution** ("Weather data by Open-Meteo.com", CC BY 4.0) on the Weather tab, as its license requires.
- The container image is labelled with its license.

---

## [3.3] - 2026-12-26

Small change to the history readout.

### Changed
- **The history chart's readout now includes the outside temperature**, for example `Fri 12:32 PM: 68°, heat 68°, cool 72°, outside 44°`. It uses the nearest outdoor reading (within an hour) and is shown even when the dashed outdoor line is off. It is left out where there is no outdoor reading.

---

## [3.2] - 2026-12-26

Documentation and screenshots brought up to date, and one data fix.

### Fixed
- **History and exports showed -1 as the outdoor temperature** for readings saved before version 2.0, when the panel had no outdoor sensor. That pushed the PDF chart's scale down to -10 and filled the outdoor column with -1. Those readings are now treated as missing: left off the chart, blank in exports.

### Changed
- **README screenshots retaken from the live system** (zone name, location and presence name redacted), so every picture shows the current page: the forecast-location outdoor temperature, the version in the sidebar and the Export menu.
- **New screenshots and sections:** zone and background shading, holiday and season themes (Christmas and a Halloween preview, light and phone), the Appearance switches and the Colors and holidays dialog, the History Export menu with a PDF report, an HTML report and a PNG chart, and the changelog page on desktop and phone.
- Documentation (`/docs`) covers the shading option on zone cards, linking to a tab (`/#system`), and the version and changelog routes.

---

## [3.1] - 2026-12-26

Small change: the changelog opens as a proper page.

### Changed
- **Clicking the version number opens the changelog as a styled page** (`/changelog`) that matches the app: the same header and left sidebar (each item links back to that tab), dark or light theme, and the version at the bottom of the sidebar. Each version is a card, with chips at the top to jump to one. The plain Markdown is still at `/changelog.md`.
- Links such as `/#system` now open the matching tab in the app.

---

## [3.0] - 2026-12-26

Optional looks for the web page, plus the version number and this changelog.

### Added
- **Appearance settings** on the System tab, saved per device. Each of the four options is a switch and all are off by default:
  - **Background shading by outside temperature.** The whole page tints from blue when cold to red when hot, and fades to almost nothing at comfortable temperatures.
  - **Zone card shading by room temperature.** This replaces the card's heating and cooling tint. The tint moves to the "Vents open" line at the bottom of the card, so heating and cooling are still visible.
  - **Holiday themes.** Colors, a header icon and drifting decorations for New Year, Mardi Gras, Valentine's Day, St. Patrick's Day, Easter, Independence Day, Halloween, Thanksgiving, Hanukkah and Christmas. Dates are worked out on the device, including Easter, Fat Tuesday and Hanukkah. Halloween (October), Thanksgiving (1 November to Thanksgiving Day) and Christmas (1 to 26 December) last most of the month. Where holidays overlap, the shorter one wins.
  - **Season themes.** Spring, summer, fall and winter, taken from the forecast location (reversed south of the equator). A holiday theme in effect overrides the season.
- **Colors and holidays** dialog: change the cold, mild, hot and accent colors of any theme (every color has a default and a reset), set the temperatures that count as cold and hot, untick individual holidays, switch decorations off, and preview any theme on any date.
- Holiday and season themes still work when background shading is off, as a flat tint in the theme's colors.
- **Version number** at the bottom of the sidebar, linking to this changelog (`/changelog.md`).
- This changelog, and the versioning rule above.
- Help tips and documentation for every new control (`/docs#appearance`).

### Changed
- Decorations are hidden when the device asks for reduced motion, and when printing.
- While any shading is on, dim secondary text is drawn a little stronger so it stays readable. A test checks every default color at full tint strength, on the page and on cards, in both the dark and light themes.

---

## [2.0] - 2026-12-26

Outdoor temperature fallback and data export.

### Added
- **Outside temperature falls back to the forecast location.** When the panel has no outdoor sensor it reports -1. The controller now uses the current temperature at the forecast coordinates instead, labels it "(forecast location)", and says "unavailable" if it has nothing recent. One value feeds the Home tab, history, time and weather rules, the widget and Home Assistant. New `outdoor.source` setting: `auto` (default), `panel` or `weather`.
- **History export** from an Export menu above the chart, and from `GET /api/history/export`:
  - JSON and CSV of every saved reading (not just the points drawn), for one zone or all zones.
  - Excel workbook: a summary sheet, a sheet and chart per zone with real dates and filters, and a run time sheet.
  - PDF report: chart, low, high and average, an hourly table, and run time and cost.
  - PNG and SVG pictures of the chart, and a self-contained HTML report with the data embedded.
  - The run time table as CSV, JSON or Excel.
- Spreadsheet-safe output: text that could be read as a formula is neutralised in CSV and Excel files.
- New dependencies: `openpyxl` and `reportlab`.

### Changed
- The weather service also reads the forecast provider's own "current temperature", which is more accurate than reading the hourly grid.

### Fixed
- PNG export laid the chart out too large so the time labels overlapped the legend.
- Export file names used UTC time instead of local time.

---

## [1.0] - 2026-12-26

First versioned release and the first commit. It gathers everything built from 2026-12-20 to 2026-12-26. Like the rest of this file it is listed newest first: the latest day is at the top, and inside each day the latest item is first. Dates are local time. Changes before this point were not versioned individually.

### 2026-12-26: gap handling, documentation and repository

- **Added:** 114 automated tests at this point.
- **Added:** a git repository for both projects, with secrets, local configuration and the history database excluded, and a blanked `docker-compose.example.yml`.
- **Added:** a full README: install, wiring, first-run checklist, a walkthrough with 12 screenshots of the live system (zone name, location and presence name redacted), recipes, automation, Home Assistant, API table, configuration reference and troubleshooting.
- **Added:** **automatic 3 degree gap.** Moving Cool to or Heat to pushes the other setpoint along to keep the required gap, and stops with a message at the limits.

### 2026-12-21: help and docs, feature build, panel bring-up and live fixes

**Evening**
- **Fixed:** **Home Assistant showed the old temperature for a few seconds after a change.** The controller now publishes the requested value straight away and the confirmed one afterwards.
- **Added:** **filter reminder.** It counts blower hours (default 800, matching the panel's own interval), shows a "Change filter" badge in the header that jumps to Maintenance, and sends a Pushover alert.
- **Fixed:** **Follow schedule did not clear Out.** It now does.
- **Fixed:** **Until next change, Hold, Out and Follow schedule gave no sign they worked.** They now flip at once, pulse until the panel confirms, and show a "Sending to the panel" notice.
- **Added:** a Serial adapter device row in the Unraid template.
- **Added:** **zone cards are shaded** blue or orange while that zone's vents are open and the system is cooling or heating.
- **Fixed:** **setpoint steppers lagged and flickered.** A slow background read could publish old values, clicks were dropped while a write was running, and a reply to an earlier click redrew an older number. Recently written values are now kept in front of stale reads for up to 2 minutes, clicks queue, and the panel is re-read in the background after a write.
- **Fixed:** the third-party `cz2` library waited for 5 unrelated frames and slept 3 seconds before every retry, and gave up after 5 tries, so a read took over 100 seconds. The Dockerfile now patches it at build time to retry after 2 frames and 0.3 seconds, up to 100 times, and fails the build if the patch no longer applies. A full read now takes about 20 to 30 seconds.
- **Fixed:** **every poll timed out after the USB-RS485 adapter was connected.** A full status read takes 20 to 30 seconds on this panel's bus, longer than the 25 second limit. The panel timeout is now 90 seconds and set with the new `CZ2_TIMEOUT` setting.

**Morning**
- **Added:** the **big feature build**:
  - **History:** temperature charts with setpoint bands and equipment shading, and a run time and estimated cost table with cost settings.
  - **Scenes:** named sets of zone settings, with an editor.
  - **Timed holds:** hold a zone for a set time, then return to the schedule.
  - **Health checks:** zone not reaching setpoint, panel lost, filter and other alerts in a "Needs attention" box and by Pushover.
  - **Room sensors:** ThermoPro Bluetooth sensors (sent from Home Assistant) on zone cards and in history, with occupancy and room temperature rule conditions.
  - **About 30 more Home Assistant entities:** equipment state, vents per zone, hold and out presets, run time, forecast, filter, per-rule sensors, a Scene select and a Controller events entity. Apostrophes in zone names become underscores in entity ids.
  - **Presence from Home Assistant**, five **blueprints** and a ready-made **dashboard** file.
  - Energy cost estimates.
- **Added:** **a `?` help tip on every control and a full documentation page** at `/docs`, with a "Learn more" link from each tip. Tests fail if a control has no tip or documentation.

### 2026-12-20: review, fixes, first deployment, Android and Home Assistant

**Evening**
- **Added:** **MQTT and Home Assistant** connected: a thermostat per zone, System mode, Away and Autonomous switches and an outdoor temperature sensor, using the Mosquitto broker.
- **Added:** the Android app builds (debug APK) and its unit tests pass. Android Studio run configurations.

**Earlier in the day**
- **Fixed:** **Android companion app review:** correct port in the docs, token made optional, a compile error removed.
- **Added:** optional Android widget setpoint buttons (off by default).
- **Added:** an **Unraid template** so the app appears as a managed container with every setting editable in Unraid.
- **Added:** deployed to an Unraid server on port 8095, read-only at first.
- **Fixed**, from a full code review:
  - Smaller fixes, including non-ASCII credentials.
  - Home Assistant thermostats no longer change the system mode. A separate System mode select does. Heat and cool setpoints sent together are written together so the minimum-gap check does not trip.
  - `/api/zone` requires an explicit `zone` field.
  - With writes enabled the app now refuses to start unless a login or API token is set (override with `ALLOW_NO_AUTH`).
  - A stuck panel could hold web threads forever. Commands now give up after 25 seconds with "panel busy", the web server runs 8 threads, and `/healthz` returns 503 when the panel has not answered for about 5 minutes.
  - Race conditions in automation, away mode, presence changes and rule edits (a re-entrant lock, and snapshots iterate over copies).
  - Edits to `weather.rules` in `config.yaml` were silently ignored after any state save. The state file now stores autonomy, weather rules and location only after they are changed in the UI or API; everything else follows `config.yaml`.
