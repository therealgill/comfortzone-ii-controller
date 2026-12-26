# Third-party software, data and credits

This project builds on other people's work. This file credits it and gives each license. The original code in this repository is under the [MIT License](LICENSE). Everything below keeps its own license.

## cz2 (the core of the panel link)

**cz2** by **Ron Isaacson**: <https://github.com/ronisaacson/cz2>. Licensed under the **MIT License**.

cz2 is the Perl program that talks to the Carrier ComfortZone II panel over RS-485: it reads the status, changes setpoints and modes, reads and writes schedules and the clock, and gives raw access to the panel's tables. This project does not reimplement any of that. The controller runs cz2 as a separate program and wraps it with a web UI, history, automation, alerts and Home Assistant support.

- **How it is included:** the Dockerfile downloads cz2 when the image is built, pinned to commit `82212f4928367f2f97a7d3462f7dc2ad7f9d80db`, and installs it in `/opt/cz2`. No cz2 source code is copied into this repository.
- **One modification:** at build time the Dockerfile edits cz2's `lib/Carrier/ComfortZoneII/Interface.pm` to retry sooner and more times when the panel misses a request (it answers only about one request in four for some tables on this installation). The edit is made with `sed` and the build fails if cz2 changes so that it no longer applies. The change is not sent back to cz2.
- **Notice kept:** cz2's own `LICENSE` stays in the image at `/opt/cz2/LICENSE`. Its text is reproduced below, as the MIT License requires.
- **Protocol research:** cz2's author notes that Carrier does not document the protocol, that several people reverse-engineered it, and that the most complete reference is the wiki of the **CZII_to_MQTT** project (<https://github.com/jwarcd/CZII_to_MQTT/wiki/Interpreting-Data>). This project owes the same debt, through cz2.

```
MIT License

Copyright (c) 2020 Ron Isaacson

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Data and services

| Name | Used for | Terms |
|---|---|---|
| **[Open-Meteo](https://open-meteo.com/)** | The forecast and the current outside temperature. The controller sends only latitude and longitude. | Weather data by Open-Meteo.com, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), so attribution is required (shown on the Weather tab). The free API is for **non-commercial** use and is rate limited, see <https://open-meteo.com/en/terms>. The controller asks about every 30 minutes. |
| **Pushover** | Phone alerts (optional) | A paid third-party service, used under its own terms. |
| **MQTT broker, Home Assistant** | Optional integration | Your own installation. |

## Color schemes

The 16 color schemes (`app/static/schemes.css`) are palettes in the style of popular editor themes: Dark+ and Light+ (Visual Studio Code), Monokai, Dracula, One Dark, Nord, GitHub Dark and Light, Tokyo Night, Gruvbox, Solarized, Night Owl, High Contrast and Quiet Light. They are not copies of those themes' files. The colors were chosen for this app, and adjusted for readable text, and the names only say which look they follow. Each of those themes belongs to its authors and is not endorsed by or connected with this project.

## Fonts

**Barlow** and **Barlow Semi Condensed**, Copyright 2017 The Barlow Project Authors (<https://github.com/jpt/barlow>), under the **SIL Open Font License 1.1**. The font files and the license text are in `hvac-cz2/app/static/fonts/` (`OFL-Barlow.txt`).

## Python packages (controller)

Pinned in `hvac-cz2/requirements.txt`. Licenses are taken from each package's own metadata.

| Package | Version | License |
|---|---|---|
| Flask | 3.0.3 | BSD-3-Clause |
| Werkzeug, Jinja2, itsdangerous, click, MarkupSafe | (installed with Flask) | BSD-3-Clause |
| blinker | (installed with Flask) | MIT |
| Waitress | 3.0.0 | Zope Public License 2.1 |
| paho-mqtt | 2.1.0 | EPL-2.0 OR BSD-3-Clause |
| PyYAML | 6.0.2 | MIT |
| openpyxl, et-xmlfile | 3.1.5 | MIT |
| ReportLab | 5.2.0 | BSD-style (ReportLab open source license) |
| Pillow (installed with ReportLab) | | MIT-CMU (HPND style) |
| charset-normalizer (installed with ReportLab) | | MIT |

## System packages in the container image

`debian:bookworm-slim`, plus `python3`, `perl`, `ca-certificates` and these Perl modules that cz2 needs: `libdata-parsebinary-perl`, `libdigest-crc-perl`, `libio-termios-perl`, `libjson-perl`, `libparams-validate-perl`. Debian packages carry their own licenses, in `/usr/share/doc/<package>/copyright` inside the image. The Perl modules are under the Perl terms (Artistic License or GPL), `libparams-validate-perl` under Artistic-2.0. They are installed, not modified or copied into this repository. `git` is used while building the image and is then removed.

## Android app (`czii-android`)

| Component | License |
|---|---|
| Kotlin, AndroidX (Compose, Activity, Core, WorkManager, Glance), kotlinx.coroutines | Apache-2.0 |
| Google Play services location (`play-services-location`) | Google APIs and Play services terms (proprietary, used as a dependency, not redistributed here) |
| JUnit 4.13.2 (tests only) | EPL-1.0 |
| `org.json` 20240303 (tests only) | The JSON License |

## Development tools

pytest (MIT) runs the tests. Node.js runs the theme tests. They are not part of the shipped image.

## No warranty

Nothing here is legal advice. Licenses were checked against package metadata and the projects' own license files on 2026-12-26. Check them again before redistributing this project or its image.
