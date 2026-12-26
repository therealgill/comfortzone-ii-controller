# Security policy

## Supported versions

Only the latest release gets fixes. This is a one-person project, so fixes are made on a best-effort basis.

## Reporting a vulnerability

Please report security problems **privately**, not in a public issue:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**.
3. Describe what you found, the version (shown at the bottom of the left menu), how to reproduce it and what an attacker could do.

If that button is not available, open an issue that only says you have a security report and asks for a private way to send it. Leave out the details.

You can expect an acknowledgement within about a week. Once a fix is released the report can be made public, with credit to you if you want it. There is no bug bounty.

People who look for problems in good faith, keep to their own installation and report privately are welcome, and no action will be taken against them.

## What is in scope

- Getting past the login (`WEB_USER` and `WEB_PASS`, or `API_TOKEN`), or changing the panel while `READ_ONLY` is on.
- Script or HTML injection in the web page, the help page or the changelog page, including through zone names, scene names or the `APP_TITLE` setting.
- Command injection or argument injection into the `cz2` program the controller runs.
- Path traversal or other file access through the web server.
- The export files (CSV, Excel, PDF, JSON), for example formulas that run when a file is opened.
- Secrets that end up in logs, API responses or exports.

## What is out of scope

- Anyone with physical access to the panel, its wiring or the RS-485 bus.
- Problems in [cz2](https://github.com/ronisaacson/cz2) itself: report those to its author. Problems in Home Assistant, Mosquitto, Pushover or Open-Meteo go to those projects.
- Running with `ALLOW_NO_AUTH=true`, or exposing the port to the internet without HTTPS and a strong password. Both are explicit choices that the documentation warns about.

## Running it safely

The controller is built for a home network.

- Keep the web port on your LAN. Do not forward it from the internet. If you need access from outside, use a VPN, or put it behind a reverse proxy with HTTPS.
- It starts **read-only**. The container refuses to switch to read-write unless a login (`WEB_USER` and `WEB_PASS`, or `API_TOKEN`) is set.
- Use a long, unique `WEB_PASS` and a random `API_TOKEN`. Change them if they might have been exposed, and the Pushover and MQTT credentials with them.
- Leave `ALLOW_RAW_WRITE` off unless you are working on the protocol. Writing raw panel tables can damage its settings.
- Before you share a log, a `config.yaml` or a `docker-compose.yml` anywhere, remove secrets and your coordinates.
- Rebuild the image now and then, to pick up updated Debian packages, and update when a new release is announced.
