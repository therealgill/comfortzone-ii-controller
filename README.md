<p align="center"><img src="docs/logo/icon-512.png" alt="CZ II logo" width="128"></p>

# ComfortZone II controller

A web app, API and automation engine for a **Carrier ComfortZone II** zoned HVAC system. It runs as one Docker container: **[cz2](https://github.com/ronisaacson/cz2)** by Ron Isaacson (a Perl script that talks RS-485 to the panel; see [Credits](#credits-and-license)) plus a Python web UI, history database, automation rules, Pushover alerts, an optional MQTT / Home Assistant bridge and Prometheus metrics with a ready-made Grafana dashboard. The wall thermostat keeps working; this is a second device on the same bus.

> An independent, community project. It is not made by, affiliated with or endorsed by Carrier. "Carrier" and "ComfortZone" are trademarks of their owners and are used here only to say which equipment this works with.

![Home tab](docs/screenshots/home.png)

*The Home tab on a live system. Screenshots in this README come from a real system with names and coordinates redacted, except the history charts, the phone views and the changelog, which show newer features and use demo data.*

**Contents**
[What it does](#what-it-does) · [Safety](#safety-defaults) · [What you need](#what-you-need) · [Wiring](#wiring) · [Install](#install) · [First run](#first-run-checklist) · [Walkthrough](#walkthrough) · [Everyday use](#everyday-use-recipes) · [Automation](#automation) · [Alerts and presence](#alerts-and-presence) · [Home Assistant](#home-assistant) · [Prometheus and Grafana](#prometheus-and-grafana) · [API](#api) · [Configuration](#configuration-reference) · [Troubleshooting](#troubleshooting) · [Development](#development) · [Limits](#known-limits) · [Reporting and security](#reporting-problems-and-security) · [Credits and license](#credits-and-license)

## What it does

- **Control every zone** from a browser or phone (on a phone each zone starts folded to one line, tap a name to open it): heat and cool setpoints, *Until next change* / *Hold* / *Out*, *Follow schedule*, timed holds ("Hold for 2 hours"), bulk changes, system mode and fan, panel clock, and the panel's own weekly schedules.
- **Keeps the 3° gap for you.** Cool must stay at least 3° above heat. If a tap would break that, the other value moves with it.
- **Scenes:** saved multi-zone settings (Guests, Sleeping in) applied in one tap, from Home Assistant, or from any automation.
- **History and cost:** temperature charts per zone, setpoint band, equipment run bars, a per-day run-time table and an estimated cost from the power and prices you enter.
- **Needs attention:** zone not reaching its setpoint, vents closed while calling, compressor short-cycling or running non-stop, wrong panel clock (optional auto-fix), and a filter reminder with a badge in the page header.
- **Automation:** time rules, away mode, weather rules (freeze and heat-wave protection from the forecast), presence, and room-sensor rules. One master **Auto** switch turns all of it off.
- **Alerts** through Pushover, and **Home Assistant** through MQTT discovery: dozens of entities, an events entity, presence and room-sensor input, five blueprints and a generated dashboard.
- **Prometheus and Grafana:** `/metrics` plus an importable dashboard for long-term graphs of temperatures, setpoints, vents, run time and health. See [Prometheus and Grafana](#prometheus-and-grafana).
- **Built-in help:** every control has a `?` tip that links to a full guide at `/docs`.

## Safety defaults

- `READ_ONLY=true` out of the box. Nothing is written to the panel until you set it to `false`.
- Every write is checked against `limits` in `config.yaml` (and clamped inside the panel's own range), paced to one per second, and listed in the activity log.
- Automation never acts just because the container started; rules fire only when their conditions *become* true.
- Raw table writes are off unless `ALLOW_RAW_WRITE=true`.
- With `READ_ONLY=false` the container **refuses to start** unless `WEB_USER` + `WEB_PASS` or `API_TOKEN` is set (override with `ALLOW_NO_AUTH=true` on a trusted network).
- Keep it on your LAN or a VPN (Tailscale). Use HTTPS through a reverse proxy before exposing it anywhere else.

## What you need

- A ComfortZone II panel (the equipment controller board with RS-485 terminals).
- A **USB-to-RS-485 adapter** (a Waveshare USB-RS485 with an FTDI chip works; the author's shows up as `/dev/ttyUSB0`).
- A Docker host within cable reach of the panel. Unraid is covered below; any Linux Docker host works.
- Optional: Pushover (phone alerts), Prometheus and Grafana for long-term graphs, Home Assistant with an MQTT broker, room sensors (for example ThermoPro Bluetooth sensors through Home Assistant).

## Try it without an HVAC system

No panel, adapter or wiring? Start the container with `MOCK_ONLY=true` and it uses a **pretend panel**, so you can try the whole app, and developers can test how it reacts to any reading:

```
docker run -d --name czii-mock -p 8095:8080 -v czii-mock-data:/data -e MOCK_ONLY=true ghcr.io/therealgill/comfortzone-ii-controller:latest
```

Open `http://localhost:8095`. A **Mock panel** link appears under the version number (at the bottom of the page on a phone). It opens a window where every value a real panel reports can be changed: mode, fan, outdoor temperature (or no sensor), humidity, equipment, the clock, and each zone's temperature, setpoints, vents and flags. It can also make the panel stop answering or reject commands, and a simulation (on by default) lets the rooms warm and cool so the equipment actually runs. Nothing in mock mode is real and nothing reaches a real panel. The setting must be exactly `true`; otherwise none of this exists. Details: [`/docs#mock-panel`](app/static/docs.html).

## Wiring

The controller board has two identical RS-485 terminal blocks, each labelled **V+, RS+, RS−, VG**, wired in parallel. The wall thermostat is on one; use the other.

| USB-RS485 adapter | Panel terminal |
|---|---|
| A+ | RS+ |
| B− | RS− |
| GND | VG |
| (nothing) | V+ |

- Switch the system off at its breaker before touching terminals, and **do not** connect V+ to the adapter.
- A/B labelling differs between makers. If you get no data, or only garbage, swap A+ and B−. On a working bus the adapter's Rx light blinks every few seconds.
- Leave the adapter's 120 Ω terminator off at first. Try it only if you see CRC or timeout errors.
- Check that the bus is alive before blaming the software: stop the container and run `stty -F /dev/ttyUSB0 9600 cs8 raw -echo; timeout 10 cat /dev/ttyUSB0 | od -An -tx1 | head`. You should see a steady pattern of frames (`09 00 01 00 ...`).

## Install

### Unraid

**From the Apps store (recommended).** The controller is listed in Unraid's Community Applications (the **Apps** tab), so there is nothing to download by hand and Unraid shows when an update is available. [Find it in the Community Applications directory](https://ca.unraid.net/apps/czii-controller-1pt28w11ky6ox1) or search inside Unraid:

1. Plug in the USB-RS485 adapter and confirm `ls /dev/ttyUSB*` shows it. (No adapter yet? You can still try the app with the [pretend panel](#try-it-without-an-hvac-system): set `MOCK_ONLY` to `true` and clear the **Serial adapter** row.)
2. Optional: create `/mnt/user/appdata/czii-controller/config/config.yaml`, starting from [`config/config.example.yaml`](config/config.example.yaml).
3. Open the **Apps** tab, search for **ComfortZone** (or *CZ2*), and click **Install** on **czii-controller**. If the Apps tab is missing, install the **Community Applications** plugin from [the Unraid forum](https://forums.unraid.net/topic/38582-plug-in-community-applications/) first.
4. Fill in the settings (the zone names, `TZ`, and a login: `WEB_USER` and `WEB_PASS`) and click **Apply**. Every setting is described in the template, and it pulls the published image `ghcr.io/therealgill/comfortzone-ii-controller`. It starts read-only, so nothing is written to the panel until you set `READ_ONLY` to `false`.
5. Open `http://<unraid-ip>:8095` (the template maps 8095 to the app's 8080), then follow the [first run checklist](#first-run-checklist).

**Without the Apps store**, add the template by hand. In an Unraid terminal, download it:

```
wget -O /boot/config/plugins/dockerMan/templates-user/my-czii-controller.xml \
  https://raw.githubusercontent.com/therealgill/comfortzone-ii-controller/main/templates/czii-controller.xml
```

Then go to **Docker > Add Container**, choose the template **my-czii-controller** and fill in the same settings.

If the log says permission denied on the serial port, run the container as root (the Unraid default), or add the container user to the group that owns the device.

**Building it yourself instead:** copy this folder to `/mnt/user/appdata/czii-controller/`, run `docker build -t czii-controller:latest .` there, and change the template's *Repository* to `czii-controller:latest`.

### Docker Compose

```
cp docker-compose.example.yml docker-compose.yml     # then edit it (it is git-ignored)
docker compose up -d --build
```

To use the published image instead of building, replace `build: .` with `image: ghcr.io/therealgill/comfortzone-ii-controller:latest`. Without Compose, run the image (or one you built) with the **device**, port 8080, volumes `/config` and `/data`, and the variables from the example file.

### Updating

With the published image: on Unraid's Docker tab choose *Check for updates* and apply the update, or `docker compose pull && docker compose up -d`. If you build it yourself: copy the new files over, rebuild the image and recreate the container with the same settings. Either way, history, scenes and saved rules live in `/data` and survive.

## First run checklist

1. Leave `READ_ONLY=true`. Open the app and check that the Home tab matches the wall thermostat. If the data is missing or stale, read the [troubleshooting](#troubleshooting) section and `docker logs czii-controller`.
2. **System > Diagnostics > Read panel tables** confirms the panel and master-controller tables read cleanly.
3. Set `READ_ONLY=false`, restart, and make one small change (a zone's heat setpoint by 1°). Confirm the wall thermostat shows it.
4. Only then add rules, weather rules or scenes.
5. Set a strong `WEB_PASS` / `API_TOKEN` before you let anything beyond your own computer reach it.

## Walkthrough

### Home tab

![Home tab](docs/screenshots/home.png)

- **Right now** summarises the system: mode, equipment, outdoor temperature, indoor humidity, fan. With no outdoor sensor on the panel it shows the temperature at your forecast location, labelled "(forecast location)".
- Each **zone card** shows the current temperature on a ribbon with the heat-to-cool band. A card is lightly tinted **blue while that zone is being cooled** and **orange while it is being heated**. The tint needs the equipment running *and* that zone's vents open (vents often sit open while the system is idle), and the note under the card also says "Cooling now" or "Heating now".
- **Heat to / Cool to** steppers change a setpoint by one degree per tap. Several taps are sent together after about 0.7 seconds. The number holds at what you asked for even while the panel takes several seconds to confirm.
- **The gap rule:** Cool must stay at least 3° above Heat (`min_gap`). If a tap would break that, the other value follows. With Cool 70 and Heat 67, lowering Cool to 68 also lowers Heat to 65. With Cool 75 and Heat 70, lowering Cool to 74 changes nothing else. If the other value would leave its allowed range, the tap is refused with a message.
- **Until next change / Hold / Out** are the panel's own flags: a temporary override that ends at the next schedule period, a hold that stays until you release it, and Out. They flip the instant you click and pulse while the panel confirms. **Follow schedule** clears all three.
- **Hold for…** holds the zone at its current setpoints for 30 minutes to 24 hours, then returns it to its schedule by itself.
- A red **Needs attention** box and a header **Change filter** badge appear when the controller notices a problem (see [Maintenance](#system-tab)).
- **Scenes** applies a saved multi-zone setting. **Change several zones** sets heat and/or cool on any list of zones at once.
- **Optional shading** (System tab, [Appearance](#appearance-and-themes)): the page background can follow the outside temperature and each zone card can follow its own room temperature. With card shading on, the blue or orange heating and cooling tint moves to the "Vents open" line at the bottom of the card, as in the picture below.

![Zone cards shaded by room temperature, with the heating tint kept on the vents line](docs/screenshots/home-shaded.png)

Hover (or tap, or tab to) any `?` for a short explanation. **Learn more** opens the matching part of the full guide.

![A help tip](docs/screenshots/help-tip.png)

Scenes are edited in a dialog: a name, how to keep it (on hold, or until the next schedule change), an optional "hold for", and per-zone heat and cool.

![Scene editor](docs/screenshots/scene-editor.png)

### Weather tab

![Weather tab](docs/screenshots/weather.png)

A 48-hour forecast (Open-Meteo, free, no account) with the current, lowest and highest temperatures, and **weather rules**: for example "when the next 24 hours dip below 32°, keep these zones' heat at 62° or more". Rules only ever raise the heat floor or lower the cool cap, never reduce comfort. Set your location in the UI or with `WEATHER_LAT` / `WEATHER_LON`.

### Schedules tab

![Schedules tab](docs/screenshots/schedules.png)

The panel's own weekly programs for each zone (four periods a day). Tap a period to change its time, heat, cool or Out, and apply it to several days or zones. Edits are written to the panel. *Reload from panel* refreshes after wall-thermostat edits.

### History tab

![History tab: three zones and the outdoor temperature](docs/screenshots/history-export.png)

![History chart and run time](docs/screenshots/history.png)

![Hovering the chart: Children's Rooms and Master Bedroom are emphasized because their band or line is under the pointer](docs/screenshots/history-hover.png)

- Choose 6 hours, 24 hours or 7 days, then tap the zone names to choose which zones are charted (all start on, and the choice is remembered; **All** and **None** are there too). Each zone has its own color: a solid line for its room temperature and a band of the same color for the heat-to-cool range it was aiming for. The bars along the bottom show equipment running (blue cooling, orange heating, red backup heat). Room sensors appear as dashed lines when exactly one zone is charted.
- **Hover** the chart (or touch it) for exact values. Zones whose band contains the pointer, or whose line passes near it, are emphasized and tagged *band* or *line* under the chart while the others fade, which helps where bands overlap.
- **Export** (above the chart) downloads the data: JSON, CSV and Excel workbooks (full-resolution readings for the selected zones or all zones), a printable PDF report, PNG and SVG pictures of the chart, a self-contained HTML report, and the run-time table as CSV or JSON.
- **Run time and cost** lists each day's hours of cooling, heating, backup heat and blower. Cost is an **estimate** from the hours and the settings below. It is not a meter reading.

The Export menu writes these files (all use the zones and range chosen above the chart):

| Choice | You get |
|---|---|
| JSON, CSV | Every saved reading (not just the points drawn) for the selected zones, or all zones. CSV opens in Excel. |
| Excel workbook | A summary sheet, a sheet and chart per zone with real dates and filters, and a run time sheet. |
| PDF report | The chart, low, high and average, an hourly table, and run time and cost. |
| PNG, SVG | Pictures of the chart with a title and legend. |
| HTML report | One self-contained file with the chart, a summary and every reading, with the data embedded. |
| Run time | The run time and cost table as CSV, JSON or Excel. |

<p>
<img src="docs/screenshots/export-pdf.png" width="330" alt="A PDF report">
<img src="docs/screenshots/export-chart.png" width="520" alt="A PNG chart export">
</p>

![An HTML report](docs/screenshots/export-report.png)

Readings saved before the outdoor-temperature fallback existed have no outdoor value, so they appear blank in exports and are left off the chart.


![Cost settings](docs/screenshots/cost-settings.png)

Enter your electricity price, an optional peak-rate window, and each piece of equipment's power (cooling compressor kW, heat pump kW, blower kW, and backup heat as electric kW or gas therms per hour with a gas price). Leave anything you do not know empty; the cost is marked `*` when something is missing.

> **Backup heat** is the panel's auxiliary-heat output. On a dual-fuel or furnace system that is probably the furnace stage. Check that it lights up when you expect.

### System tab

![System tab](docs/screenshots/system.png)

- **Heating and cooling:** system mode (Heat, Cool, Auto, Emergency heat, Off), fan (Auto or Always on), and an option to use zone 1's settings for every zone.
- **Away:** holds every zone at the away setpoints and pauses time rules. Weather rules still protect the zones they cover.
- **Leaving and arriving:** turn Away on automatically when everyone has left, driven by Home Assistant or a phone automation app that calls the API. Includes who is home, and **Send a test alert** for Pushover.
- **Panel clock:** shows the panel's time, with **Match this server's time** and manual set.
- **Room sensors:** readings forwarded from Home Assistant, with how old each is.
- **Maintenance:** the blower-hours filter counter and the **Filter changed** button. The reminder defaults to **800 blower hours**, matching the interval programmed in the panel. When it is due, a *Change filter* badge shows in the header on every tab, a Pushover alert is sent, and Home Assistant is told. This is the controller's own counter, not the panel's CLEAN FILTER message (see [limits](#known-limits)), so when you change the filter, clear the message on the panel *and* press **Filter changed** here.
- **Appearance:** four optional switches, all off by default and saved per device: shade the page background by outside temperature (blue when cold, red when hot), shade each zone card by its room temperature, **holiday themes** (New Year, Mardi Gras, Valentine's Day, St. Patrick's Day, Easter, Independence Day, Halloween, Thanksgiving, Hanukkah, Christmas, with the month-long ones lasting most of the month) and **season themes** from your forecast location. A holiday overrides a season. **Colors and holidays** lets you change any theme's colors (each has a default and a reset), the temperature ranges, which holidays are themed, and preview any theme on any date. With zone shading on, the heating and cooling tint moves to the card's "Vents open" line.
- **Home Assistant:** links to the dashboard file and the blueprints.
- **What the controller did:** the activity log (who changed what, rule firings, rejected commands).
- **Diagnostics:** raw table reads and, if enabled, raw writes.

### Color schemes

System tab, **Appearance > Color scheme** recolors the whole app, the help page and the changelog page in the style of a popular editor theme. Pick one and it applies at once, and is remembered on that device.

![The Color scheme menu on the System tab](docs/screenshots/scheme-picker.png)

- **Dark:** Dark+, Monokai, Dracula, One Dark, Nord, GitHub Dark, Tokyo Night, Gruvbox Dark, Solarized Dark, Night Owl, High Contrast.
- **Light:** Light+, Solarized Light, GitHub Light, Gruvbox Light, Quiet Light.
- **Default** keeps the app's own colors and the header's dark switch. While a scheme is chosen that switch is greyed out, because each scheme is either dark or light.
- Schemes work with the temperature shading and the holiday and season themes below. The palettes are inspired by the popular themes and tuned for readable text, which is tested for every scheme, also on the strongest shading. They are not copies of any editor's theme files.

![All 16 color schemes](docs/screenshots/schemes-gallery.png)

| Dracula, with temperature shading | Solarized Light |
|---|---|
| ![Home tab in Dracula](docs/screenshots/home-dracula.png) | ![Home tab in Solarized Light](docs/screenshots/home-solarized-light.png) |

### Appearance and themes

System tab, **Appearance**. Four optional switches, all off by default and saved on the device you use (a phone and a computer can differ). Nothing here changes the panel.

![The Appearance switches](docs/screenshots/appearance.png)

| Switch | What it does |
|---|---|
| **Shade the background by outside temperature** | Tints the whole page from blue when cold to red when hot, fading to almost nothing at comfortable temperatures. |
| **Shade zone cards by room temperature** | Tints each card by that room's temperature. This replaces the card's heating and cooling tint, which moves to the "Vents open" line. |
| **Holiday themes** | Colors, a header icon and drifting decorations for New Year, Mardi Gras, Valentine's Day, St. Patrick's Day, Easter, Independence Day, Halloween, Thanksgiving, Hanukkah and Christmas. Halloween, Thanksgiving and Christmas last most of the month. Where holidays overlap the shorter one wins. |
| **Season themes** | Spring, summer, fall and winter from your forecast location (reversed south of the equator). A holiday in effect takes priority. |

The theme that wins (holiday, then season, then standard) supplies the colors for the temperature shading. Here is Christmas, which is in effect as these screenshots were taken, with both kinds of shading on:

![Christmas theme](docs/screenshots/theme-christmas.png)

**Colors and holidays…** opens the settings. Every color has a default and you can change any of them (cold, mild, hot and the accent, per theme), reset a theme, set which temperatures count as cold and hot, untick holidays you do not want, turn the decorations off, and **preview** any theme on any date.

![Colors and holidays dialog](docs/screenshots/appearance-dialog.png)

A light page works with every theme (Halloween previewed here), and so does a phone:

<p>
<img src="docs/screenshots/theme-halloween-light.png" width="520" alt="Halloween theme, light page">
<img src="docs/screenshots/phone-theme.png" width="200" alt="Valentine's Day theme on a phone">
</p>

Decorations are hidden when your device asks for reduced motion, and when printing. Page text stays readable on every default color, and a test checks this.

### Version and changelog

The version is shown at the bottom of the sidebar (at the bottom of the page on a phone). Click it to open the changelog, which lists every change newest first.

![The changelog page](docs/screenshots/changelog.png)

<img src="docs/screenshots/phone-changelog.png" width="220" alt="The changelog on a phone">

### Documentation page

![The /docs page](docs/screenshots/docs.png)

`/docs` (or the book icon in the header) is the full guide: every control, every setting, rules, Home Assistant, troubleshooting.

### On a phone

The UI is mobile first. Add it to the home screen for an app-like launcher. The sidebar becomes a bar along the bottom, and each zone folds to one line (tap its name to open it) so all of them fit on one screen.

<p>
<img src="docs/screenshots/phone-home.png" width="260" alt="Home tab on a phone">
<img src="docs/screenshots/phone-history.png" width="260" alt="History tab on a phone">
</p>

A light theme is also available (the moon switch in the header):

![Light theme](docs/screenshots/home-light.png)

## Everyday use: recipes

| I want to… | Do this |
|---|---|
| Change one zone's temperature | Home tab: tap − or + on Heat to / Cool to. It lasts until the next schedule period (*Until next change*). |
| Keep it that way until I say | Tap **Hold** on the zone, or change the number and use **Hold for…** to set a time limit. |
| Warm the house for guests for 4 hours | Create a scene (Home tab, *Create your first scene*): zones, heat/cool, mode *On hold*, hold for 4 hours. Apply it with one tap. |
| Go back to the weekly program | **Follow schedule** on the zone. |
| Leave for a few days | System tab, **Away mode**. Turn it off when you are back (or let presence do it). |
| Stop all automation for a while | Turn the header **Auto** switch off. It only does what you click. |
| Protect against a freeze | Weather tab, **Add a rule**: forecast low below 32°, zones, heat floor 62°. |
| Pre-cool before expensive evening power | Add time rules (see [Automation](#automation)); watch the cost table on the History tab. |
| Stop conditioning a sunroom nobody uses | Add a `vacant_for` rule using a room sensor. |
| Change the air filter | Swap the filter, clear CLEAN FILTER on the panel, press **Filter changed** (System > Maintenance). |

## Automation

- The header switch **Auto** is the master switch for everything automatic: time rules, the hold timeout, weather rules and presence-driven Away. Off means the controller only does what you click. It is remembered across restarts.
- **Away** holds all zones at the away setpoints and pauses time rules. Weather rules still apply.
- **Time rules** live in `config.yaml`. A rule fires when its conditions *become* true and, with `resume_on_exit: true`, hands the zone back to its schedule when they stop being true. Quote times (`"22:30"`).

  | Condition | Meaning |
  |---|---|
  | `days`, `between` | Days of the week and a time window |
  | `outdoor_below`, `outdoor_above` | The panel's outdoor sensor (needs one fitted) |
  | `away` | `true` or `false` |
  | `occupied`, `vacant_for`, `room_below`, `room_above` | Room sensors sent from Home Assistant |

  ```yaml
  automation:
    rules:
      - name: Sunroom empty
        when: {vacant_for: {sensor: office, minutes: 30}}
        then: {zones: [4], heat: 64, cool: 80, mode: hold}
        resume_on_exit: true

      - name: Pre-cool
        when: {between: ["13:00", "15:00"], days: [mon, tue, wed, thu, fri]}
        then: {zones: all, cool: 72, mode: temp}
      - name: Peak, ease off
        when: {between: ["15:00", "20:00"], days: [mon, tue, wed, thu, fri]}
        then: {zones: all, cool: 77, mode: temp}
        resume_on_exit: true
  ```

- **Weather rules** compare the forecast low/high over the next N hours (or the current outdoor temperature) with a threshold, and then keep the chosen zones at or above a heat floor and/or at or below a cool cap. A rule that is active holds the zone; when it clears (past a margin) the zone returns to its schedule. If you change a held zone by hand the controller leaves it alone until the rule clears. If the forecast is older than `max_age_hours` (6), nothing changes.
- `config.yaml` values for autonomy, weather rules and location are **defaults**: once you change one in the UI it is saved in `/data/state.json` and overrides the file. Delete that key to follow the config again.
- Rules are loaded when the container starts. A rule with a typo is skipped and the reason is logged.

## Alerts and presence

- **Pushover:** set `PUSHOVER_TOKEN` and `PUSHOVER_USER`. Alerts for weather rules starting or ending, the panel becoming unreachable (after three failed polls) or recovering, presence changes, Away/Auto changes not made from the web page, hold timeouts, and `health` problems (including the filter reminder). Choose which with `notifications.events`.
- **Presence:** phones or Home Assistant `POST /api/presence` with `{"who":"Alex","home":false}`. When nobody is home, Away turns on; when anyone gets home it turns off, but only if presence turned it on. Needs Auto on and `READ_ONLY=false`.
- **Widgets and automation apps** (a phone home-screen widget, Home Assistant, shortcuts) can use `GET /api/widget?zones=1,2` with `Authorization: Bearer <API_TOKEN>`.

## Home Assistant

Set `MQTT_HOST` (and `MQTT_USER` / `MQTT_PASS`) and point Home Assistant's MQTT integration at the same broker. Everything appears automatically as one **ComfortZone II** device. Entity ids look like `climate.comfortzone_ii_living_room` (apostrophes become underscores: `climate.comfortzone_ii_children_s_rooms`).

| Entity | Notes |
|---|---|
| Climate, one per zone | Temperature, heat and cool setpoints (read/write), action (heating, cooling, idle) and presets (temporary, hold, out; none follows the schedule) |
| System mode, Scene | Selects (Scene appears once you have defined scenes) |
| Away mode, Autonomous control | Switches |
| Outdoor temperature, Indoor humidity, Equipment | Sensors (outdoor uses the forecast location's temperature when the panel has no sensor) |
| *Zone* vents | Damper position per zone |
| Compressor, Backup heat, Reversing valve, Blower fan | Binary sensors |
| Panel reachable, Needs attention | Connectivity and problem sensors |
| Forecast low/high, run time and energy/cost today | Sensors (cost needs the cost settings) |
| Filter blower hours, Filter changed | Counter and a reset button |
| Weather rule, *Person* home | One binary sensor each |
| Controller events | Event entity: `weather_active`, `weather_cleared`, `panel_lost`, `panel_recovered`, `presence_changed`, `away_on`, `away_off`, `autonomy_changed`, `hold_released`, `timer_ended`, `scene_applied`, `health_issue`, `health_cleared` |

**Blueprints** (Home Assistant 2024.10 or newer) are served by the app at `/ha/blueprints/<name>.yaml`: *tell the controller who is home*, *send a room sensor*, *send room occupancy*, *react to controller events* and *apply a scene*. Save each into Home Assistant's `config/blueprints/automation/czii/`, then use them from *Settings > Automations > Create > Use a blueprint*.

**Dashboard:** `/ha/dashboard.yaml` is generated from your zone names. Create an empty dashboard in Home Assistant, open it, choose *Edit > Raw configuration editor* and paste the file.

**ThermoPro (or any) room sensors:** create a sensor in Home Assistant, use the *send a room sensor* blueprint with a short id such as `office`, optionally link it to a zone under `room_sensors:` in `config.yaml`, and it appears on the zone card, in History, and in rules. Readings older than 30 minutes are ignored.

**MQTT commands** (under `czii/`, retained commands are ignored): `zone/<n>/heat/set`, `cool/set`, `hold_for/set` (minutes, 0 releases), `preset/set`, `system/mode/set`, `away/set`, `autonomy/set`, `scene/set`, `filter/reset`, `presence/<name>/set`, `sensor/<id>/temp`, `occupancy/<id>/set`. A change you make from Home Assistant is shown there at once and corrected if the controller refuses it. Full reference: `/docs#home-assistant`.

## Prometheus and Grafana

`/metrics` serves the readings in Prometheus's text format, so you can graph zone temperatures against their setpoints, outdoor temperature, equipment run time and more in Grafana. It is always on, uses the same login as the rest of the app, and reads only the controller's saved copy of the panel, so a scrape never touches the panel. A ready-made dashboard is in [`docs/grafana/czii-dashboard.json`](docs/grafana/czii-dashboard.json) (Grafana: Dashboards, New, Import). The full scrape configuration and the list of metrics are in the help page at `/docs#prometheus`.

```
scrape_configs:
  - job_name: czii
    scrape_interval: 30s
    static_configs:
      - targets: ["192.168.1.20:8095"]
    authorization:                      # with API_TOKEN; or use basic_auth with WEB_USER / WEB_PASS
      credentials_file: /etc/prometheus/czii.token
```

**Grafana:** add Prometheus as a data source, then import `docs/grafana/czii-dashboard.json` (Dashboards, New, Import). It has 14 panels and asks which data source to use. The full list of metrics is in the in-app guide at `/docs#prometheus`.

**On Unraid:** install Prometheus and Grafana from the Apps store. Put `prometheus.yml` and the token file in Prometheus's config folder, and run both containers as user `99:100` (Extra Parameters: `--user 99:100`) so they can write their data folders. Grafana listens on port 3000 by default; if another service has it, map a different host port. Use the server's IP address, not `localhost`, in the data source URL and the scrape target.

Prometheus keeps 15 days of data by default; add `--storage.tsdb.retention.time=30d` (or longer) to keep more. Run-time and trend panels need a few hours of data before they say much.

## API

JSON over HTTP. Authenticate with `WEB_USER`/`WEB_PASS` (basic auth) or `Authorization: Bearer <API_TOKEN>`. `/healthz` needs no login.

| Method and path | Purpose |
|---|---|
| `GET /api/status` | Everything the UI shows: panel status, zones, health, scenes, timers, weather, sensors |
| `POST /api/zone` | `{zone, heat, cool, mode, temp, hold, out, for_minutes}`; `zone` may be a number, a list or `"all"` |
| `POST /api/system` | `{mode, fan, all}` |
| `POST /api/autonomy`, `/api/away`, `/api/time` | Master switch, away mode, panel clock |
| `GET /api/schedules`, `POST /api/schedule` | Read and edit panel schedules |
| `POST /api/scenes`, `/api/scene/apply` | Save scenes, apply one |
| `POST /api/sensor` | `{id, temp, humidity, occupied}` room-sensor reading |
| `GET /api/history`, `/api/runtime` | Chart and run-time data |
| `GET /api/history/export` | Download: `?format=json\|csv\|xlsx\|pdf&zone=<n>\|all&hours=<n>`, or `&dataset=runtime&days=<n>` |
| `POST /api/energy`, `/api/filter/reset` | Cost settings, filter counter |
| `POST /api/weather/rules`, `/location`, `/refresh` | Weather rules, location, forecast refresh |
| `POST /api/presence`, `/api/presence/auto` | Who is home, automatic Away |
| `GET /api/widget` | Small payload for widgets |
| `GET /changelog`, `/changelog.md` | The changelog as a page, and as plain Markdown. `version` is also in `GET /api/status` |
| `POST /api/notify/test` | Send a Pushover test |
| `POST /api/raw/read`, `/read_all`, `/write` | Diagnostics (writes need `ALLOW_RAW_WRITE=true`) |
| `GET /ha/dashboard.yaml`, `/ha/blueprints/<name>.yaml` | Home Assistant files |

## Configuration reference

**Container settings** (environment variables; the Unraid template lists them all):

| Variable | Default | Meaning |
|---|---|---|
| `CZ2_CONNECT` | `/dev/ttyUSB0` | Serial device, or `host:port` for a serial-to-WiFi gateway |
| `CZ2_ZONES` | | Zone count (`4`) or names in panel order |
| `CZ2_ID` | `99` | This controller's id on the bus (must be unique) |
| `CZ2_TIMEOUT` | `90` | Seconds to wait for the panel before giving up a command |
| `READ_ONLY` | `true` | Block all writes |
| `POLL_SECONDS` | `30` | Time between panel reads |
| `MOCK_ONLY` | `false` | `true` uses a pretend panel with no hardware, and shows the Mock panel window (see [Try it without an HVAC system](#try-it-without-an-hvac-system)) |
| `APP_TITLE` | `Home comfort` | The name in the header, browser tab, help and changelog pages and the installed app (up to 40 characters) |
| `WEB_USER`, `WEB_PASS`, `API_TOKEN` | | Logins; required once `READ_ONLY=false` |
| `ALLOW_RAW_WRITE`, `ALLOW_NO_AUTH` | `false` | Safety overrides |
| `WEATHER_LAT`, `WEATHER_LON` | | Forecast location |
| `PUSHOVER_TOKEN`, `PUSHOVER_USER`, `PUSHOVER_DEVICE` | | Phone alerts |
| `MQTT_HOST`, `MQTT_PORT`, `MQTT_USER`, `MQTT_PASS`, `MQTT_PREFIX` | `czii` prefix | Home Assistant bridge |
| `TZ` | | Time zone (rules and history use it) |
| `LOG_LEVEL`, `HISTORY_PATH` | | Logging, history database location |

**`config.yaml`** (see `config/config.example.yaml`): `limits`, `automation` (rules, away, hold timeout), `weather`, `presence`, `notifications`, `history`, `room_sensors`, `energy`, `health` (thresholds, filter hours, clock auto-sync) and `scenes`.

**Data** in `/data`: `state.json` (settings changed in the UI, scenes, timers) and `history.db` (charts, run time, counters). Back these up if you care about them.

## Troubleshooting

| Symptom | What to check |
|---|---|
| "Panel not answering" / unhealthy container | `docker logs czii-controller`. Check the wiring and that `/dev/ttyUSB0` is mapped (`docker inspect`). Swap A+/B− if you see nothing, and see the note on slow replies below. |
| Polls fail with "No reply received" or timeouts | The tables on device 9 (outdoor, dampers, equipment) answer only about one request in four on some buses. The image patches `cz2` to retry quickly and many times (see the `Dockerfile`); a full read takes 20-30 seconds. Raise `CZ2_TIMEOUT` if needed. |
| A change snaps back, then returns | Reads take 10-20 seconds, so a screen can briefly show older data. The app overlays your recent changes until the panel confirms them. If a change never takes effect, check the activity log for a refusal. |
| Outdoor temperature says "(forecast location)" | No outdoor sensor is wired to the panel (it reports -1), so the temperature at your forecast location is used. Set `outdoor.source` to change this. |
| Cost shows a dash | Enter prices and equipment power under History > Cost settings. |
| A room sensor shows stale | Home Assistant is not sending it; check the blueprint automation and the id spelling. Readings over 30 minutes old are ignored. |
| Container will not start with `READ_ONLY=false` | Set `WEB_USER` + `WEB_PASS` or `API_TOKEN`. |
| Serial "permission denied" | Run as root, or add the user to the device's group. |

## Reporting problems and security

Bugs and ideas go in the issue forms. They ask you to remove passwords, tokens and your coordinates first, because logs and config files can contain them. **Security problems should be reported privately**: see [SECURITY.md](SECURITY.md) for how, what is in scope and how to run the controller safely. Every push and pull request runs the tests and builds the Docker image (see `.github/workflows/ci.yml`).

## Credits and license

**cz2 does the talking to the panel.** Everything that reads from or writes to the ComfortZone II goes through **[cz2](https://github.com/ronisaacson/cz2) by Ron Isaacson** (MIT License), an open-source Perl program that speaks the panel's RS-485 protocol. This project wraps it with the web UI, history, scenes, automation, alerts, exports and the Home Assistant bridge, but it does not replace it, and it would not exist without it. The Docker image downloads cz2 at a pinned commit when it is built, keeps cz2's `LICENSE` at `/opt/cz2/LICENSE`, and applies one build-time patch to its retry timing (see [Troubleshooting](#troubleshooting)). Thank you, Ron.

cz2's own README credits the reverse-engineering work behind the protocol, in particular the wiki of the [CZII_to_MQTT](https://github.com/jwarcd/CZII_to_MQTT/wiki/Interpreting-Data) project. That research is what makes any of this possible.

Also used, with thanks: Flask, Waitress, paho-mqtt, PyYAML, openpyxl and ReportLab (Python); the Barlow fonts (SIL Open Font License); and [Open-Meteo](https://open-meteo.com/) for weather data (CC BY 4.0, free for non-commercial use). Every dependency and its license is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**License:** the original code in this repository is under the [MIT License](LICENSE). MIT was chosen because it is the license of cz2, the project this one depends on most, it is compatible with every other dependency, and it keeps reuse simple. This license covers the original code in this repository. It does not cover the third-party software and data described in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), which keep their own licenses.

## Development

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest tests          # about a minute; uses tests/mock_cz2, a fake panel
```

- `app/main.py` controller, API and MQTT bridge · `app/mockpanel.py` the pretend panel · `app/metrics.py` the Prometheus page · `app/store.py` history, run time, cost · `app/features.py` scenes, holds, room sensors, health · `app/ha/` Home Assistant files · `app/static/` the single-page UI and the docs page.
- **Versioning:** versions are `MAJOR.MINOR` in `app/VERSION`, shown at the bottom of the sidebar. Bump minor for small changes and bug fixes, and major for big features, and add an entry to the top of `CHANGELOG.md` in the same change. A test fails if the two disagree. See [CHANGELOG.md](CHANGELOG.md).
- Every control in the UI needs a `?` help entry and a section in `app/static/docs.html`; `tests/test_app.py` fails otherwise.
- `app/mockpanel.py` is the pretend panel behind `MOCK_ONLY=true` (see above). Run the app on it with `MOCK_ONLY=true STATE_PATH=/tmp/czii/state.json python -m app.main`. `tests/dev_server.py` runs the UI against the fake `cz2` script instead.
- Tests do not exercise real serial hardware.
- **Releasing:** set the version's date in `CHANGELOG.md` (an `Unreleased` entry is refused), commit, then tag the commit with the version and push the tag: `git tag v3.10 && git push origin v3.10`. The tag must equal `app/VERSION`. The release workflow runs the tests, builds the image for amd64 and arm64, pushes it to GitHub's container registry as `ghcr.io/<owner>/<repository>` (tagged with the version and `latest`) and creates a GitHub release whose notes are that version's changelog entry. The first time, set the package to **public** under the repository's Packages settings so Unraid and Docker can pull it without a login.

## Known limits

- The panel protocol is reverse engineered by others; verify each kind of write on your own panel before relying on it.
- The cz2 serial path is marked untested by its author. If direct serial misbehaves, a serial-to-WiFi gateway (`CZ2_CONNECT=host:port`) is the documented alternative.
- The panel's CLEAN FILTER message is not readable through cz2 and the protocol does not document it, so the app counts blower hours instead. Table 1 row 17 byte 4 holds the panel's interval (times 400 hours).
- Run time is what the panel reports (compressor, backup heat, blower), sampled every poll. Very short cycles can be missed. What counts as "backup heat" depends on how your equipment is wired.
- Home Assistant blueprints and the dashboard have been loaded into Home Assistant and validated, but not exercised end to end.
- `/healthz` returns 503 when the panel has not answered for several minutes, so Docker shows the container unhealthy.
- A schedule's data is cached for 5 minutes in the UI; use *Reload from panel* after wall-panel edits.
