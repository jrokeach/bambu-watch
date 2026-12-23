# bambu-watch

Watches Bambu Lab printers from this Mac and sends an alert when a print looks failed.

Every 10 minutes launchd starts one short pass. For each printer it reads the status over local MQTT and stops there unless a print is running. If one is, it takes one camera frame, asks Claude once whether it looks failed, and alerts only on a clear failure.

It never controls a printer. The only message it publishes is `pushall`, a request for the current status, and a test checks that. It does not need Developer Mode.

## Set up

1. Add each printer, using the IP address shown on its screen. Models: `p1s`, `p1p`, `a1`, `h2d`.

       ./bambu-watch add p1s --ip 192.168.1.50 --model p1s

2. Save each access code. You type it at a hidden macOS Keychain prompt.

       ./bambu-watch set-code p1s
       ./bambu-watch set-code a1
       ./bambu-watch set-code h2d

3. Turn on each camera at the printer's screen. A1: Camera Options > Video. H2D: LAN Only Liveview.

4. Give the background job its own Claude login. This prints a long-lived token, and the second command stores it in Keychain.

       claude setup-token
       ./bambu-watch set-claude-token

5. Choose the alert channel: `ntfy` or `off`. With `off`, alerts are only written to the log.

       ./bambu-watch alerts ntfy

6. Start it.

       ./bambu-watch install

## Test

| What | Command |
| --- | --- |
| Status and camera of one printer | `./bambu-watch frame p1s` |
| Judge the fake failure | `./bambu-watch test-image tests/fake-failure.jpg` |
| Judge the fake good print | `./bambu-watch test-image tests/fake-ok.jpg` |
| Fake failure, with a real push to the phone | `./bambu-watch test-image tests/fake-failure.jpg --push` |
| Judge your own photo | `./bambu-watch test-image photo.jpg --layer 50 --layers 200` |
| One full pass now | `./bambu-watch run` |
| Code tests, using fake printers | `/usr/bin/python3 -m unittest discover -s tests` |

If a command says `No route to host` but the printer is on, macOS is blocking your terminal app. Turn that app on in System Settings > Privacy & Security > Local Network, then quit and reopen it. The scheduled job does not depend on this setting.

## Pause, resume, remove

    ./bambu-watch status
    ./bambu-watch pause              # stays paused after a restart
    ./bambu-watch resume
    ./bambu-watch uninstall          # removes the launchd job, keeps settings
    ./bambu-watch uninstall --purge  # also removes settings, frames, logs, Keychain entries

If you move this folder, run `install` again.

## When it alerts

- Once per failure, not once per cycle. It alerts again in the same print only if the failure gets worse (a lifted corner becomes spaghetti), or if two good frames in a row were followed by a new failure.
- A new print starts fresh.
- If an alert cannot be delivered, the next pass tries again.
- If Claude is unsure, for example because the chamber is dark, it only logs that. Leave the printer light on.
- If a printer, camera or Claude cannot be reached, that is only logged too. Check `status` now and then.

## Where things are

- Log: `~/Library/Logs/bambu-watch.log` (at most about 3 MB)
- Settings and the last 5 frames per printer: `~/Library/Application Support/bambu-watch/`
- Access codes, Claude token, ntfy topic: Keychain, service `bambu-watch`
- `config.json` in the settings folder can also set `model` (default `sonnet`), `interval_seconds` and `keep_frames`. Run `install` again after changing the interval.
