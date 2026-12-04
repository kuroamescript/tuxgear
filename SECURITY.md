# Security Policy

## Supported versions

Security fixes are made for the latest release only.

## What TuxGear sends to your devices

TuxGear sends no network traffic. Reading battery state and mouse values sends only queries. Changing mouse and headset settings is the only thing that writes. Mouse settings are written in two cases, headset settings in one.

### Reading

- Kernel path: reads `/sys/class/power_supply`; nothing is sent.
- HID++ 2.0 fallback: `ROOT.GetProtocolVersion` pings to device index 0xFF (the device itself) and then 1 to 6 (receiver slots) until one answers, `ROOT.GetFeature` lookups for the battery features 0x1004, 0x1000 and 0x1001, and one battery read request. To tell a mouse that charges by cable from the same mouse behind its receiver, it also sends a `ROOT.GetFeature` lookup for 0x0003 and the device info request (0x0003 function 0), which returns the unit id. It queries only hidraw nodes of Logitech devices (VID 046d) that expose HID++ report ID 0x11, are not covered by a kernel battery, and have no child hidraw nodes (a receiver whose paired devices have their own nodes is skipped; those nodes are queried instead).
- A50 X driver: the battery status request. The base cannot report its sidetone, noise filter or brightness, so these are never read.
- Mouse discovery, in the window and tray only: after each device scan (at start, then every 60 seconds, and whenever a scan is requested, for example with Search again), and when a connect notification arrives for a slot where no answering mouse is known. TuxGear asks every hidraw node of a Logitech device (VID 046d) that exposes HID++ report ID 0x11: on a receiver (one bound to the `logitech-djreceiver` driver, or 046d:c52b, c548, c54d, c539 or c53a) device indexes 1 to 6 (receiver slots), on any other node device index 0xFF. Each of them gets `ROOT.GetProtocolVersion`, and a device that answers with HID++ 2.0 or newer gets `ROOT.GetFeature` lookups for 0x2201 and 0x2202 (DPI). These can be keyboards and other devices paired to a receiver, and nodes the battery fallback skips. A device that has 0x2201 or 0x2202 also gets the lookups and reads of 0x0003 (device info: unit and model id) and 0x0005 (device name).
- Mouse settings: for each mouse found, also one found by an earlier scan (at its last node and slot), TuxGear then reads its current values: `ROOT.GetFeature` lookups for 0x0003, 0x2201, 0x2202, 0x8061, 0x8100, 0x1B0C and 0x1D4B, and the getters 0x0003 function 0, 0x2201 functions 1 and 2, 0x2202 functions 2 and 5, 0x8061 functions 1 and 2, 0x8100 function 2, and 0x1B0C functions 0 and 2. Before each change it reads the device info (0x0003) again to check that the same mouse answers.
- Connection watcher: TuxGear keeps the hidraw node of each mouse it found open, read-only, until the node goes away or TuxGear quits. It reads every frame that arrives on that node and reacts only to connect notifications (the receiver's link notification and the mouse's 0x1D4B event). It ignores all other frames and keeps nothing of them.
- HeadsetControl, only when the optional `headsetcontrol` program is installed: with each device scan, TuxGear runs `headsetcontrol -d 046d:PPPP -o json` once for each Logitech USB device that is not a receiver, not a receiver's paired device and not the A50 X. A device that answers with no headset (or an old HeadsetControl without an API version) is not asked again until TuxGear restarts. `tuxgear probe` also runs `headsetcontrol --test-device -o json`, a mock device that touches no hardware, and `headsetcontrol --version` if that fails. The program is started with an argument list, never through a shell; its output is only parsed as JSON. Headsets of other brands are never asked.

`tuxgear probe` reads device descriptors and prints them; it does not upload anything.

### Writing to a mouse

TuxGear writes to a mouse only to apply a setting you chose. It writes in two cases:

1. **When you click.** Changing a value or picking a profile in the window writes the matching setting, and nothing else. The first change while "Mouse profile" is active saves the mouse's current values as a new profile, "Own profile", switches the mouse to host mode and writes that profile.
2. **In the background, when the mouse connects or TuxGear starts.** TuxGear then writes your saved active profile, and only that. This happens only if "Load the saved profile when the mouse connects" is on, a saved profile is active (not "Mouse profile"), and the mouse is verified or "Allow changes on untested devices" is on. At start it applies only to a mouse that is in its onboard mode. A mouse without onboard profiles (no 0x8100) has no such mode: it gets the saved profile when TuxGear starts and finds it, and again when TuxGear finds it again after it was gone. A later device scan does the same when it finds the mouse in its onboard mode after it was in host mode, missing or on another node (switched off and on, or replugged, without a connect notification TuxGear saw). Quitting TuxGear or turning the option off writes nothing.

Every write is read back. If the mouse reports a different value, the window shows the difference.

The commands TuxGear may send are a fixed list in the code. Any other command is refused before it is sent:

| Feature | Function | What it writes |
| --- | --- | --- |
| 0x2201 | 3 | DPI of older mice (no lift-off distance) |
| 0x2202 | 6 | DPI and lift-off distance |
| 0x8100 | 1 and 3 | Onboard profile mode and the active onboard profile, only to switch the mouse to host mode and to go back to "Mouse profile" |
| 0x1B0C | 1 | Analog buttons: actuation point, rapid trigger, haptics |

Never written: the report rate (0x8061; the tested mouse accepts the command but keeps its rate, so the window only shows it), the mouse's onboard profile memory (0x8100 functions 6, 7 and 8), device reset (0x1802), firmware, and everything else not in the table.

Writing is allowed only on mice marked verified. Other mice need "Allow changes on untested devices" turned on. Going back to "Mouse profile" is the exception: it always writes, also on a mouse that is not verified and without "Allow changes on untested devices", and also when you delete the active profile. On a mouse without onboard profiles it writes the default DPI the mouse reports instead of the onboard mode. It writes back the analog button values the mouse had when TuxGear first saw it in onboard mode (when they were recorded), then sets onboard mode (0x8100 function 1) and onboard profile 1 (0x8100 function 3), even if another onboard profile was active before.

Settings made this way live in the mouse's working memory and are lost when it is switched off. TuxGear applies them again on the next connect, if it is running, "Load the saved profile when the mouse connects" is on, a saved profile is active, and the mouse is verified or "Allow changes on untested devices" is on. Without TuxGear the mouse uses its own stored profile. Profiles are saved in `~/.config/tuxgear/profiles.json` (mode 0600). A damaged file is never overwritten.

If Solaar runs at the same time, it resets the mouse to its own values when the mouse connects. The Settings page warns about this.

### Writing to a headset

TuxGear writes to the A50 X base station only when you click a sidetone, noise filter or brightness option in the window. The headset is never written in the background: not at start, not when it connects, not when you quit.

The base keeps the sidetone and the brightness itself, also after you switch the headset off and after you unplug the base. TuxGear does not need to send them again.

A headset that HeadsetControl supports is written only when you click "Hear your own voice" or "Light" and only after you turn on "Allow changes on untested devices". TuxGear then runs `headsetcontrol -d 046d:PPPP -s LEVEL -o json` (LEVEL 0 to 128) or `headsetcontrol -d 046d:PPPP -l 0 -o json` or `-l 1 -o json`, once per click, never in the background. A write that HeadsetControl does not report as successful is shown as not confirmed and is not saved.

The commands are vendor HID reports (report 0x02) to the base. They are a fixed list in the code. Any other command or value is refused before it is sent:

| Command | What it writes | Values |
| --- | --- | --- |
| `0x0F` | Base station brightness | 0 to 100 (the window offers Off, 25, 50, 75 and 100 %) |
| `0x09` | Sidetone | 0 to 6 (Off, 1 to 6) |
| `0x14` | Microphone noise filter | 0, 1, 2 and 4 (Off, Night, Home, Tournament) |

Each write needs the base's confirmation. Without it the window says so and the value is not saved. Before each write TuxGear checks that the device path still belongs to the A50 X.

Nothing else is written to the base. The noise filter levels are documented for the A50 Gen 5. The A50 X base confirms any value for `0x14`, so its confirmation does not check the value: only the four levels above are sent, never the undocumented 3.

The window shows the value you last set in TuxGear, or "unknown" until you set one. These values are stored in `~/.config/tuxgear/profiles.json`.

## Sound

The Sound section works for a Logitech USB headset output: the A50 X Game channel first, else the first other Logitech USB output. TuxGear changes your audio setup only in the cases below. It does this after you change something in the window, or when a scan (also at start) finds that the sound file was written for another headset than the connected one. The audio is restarted only after you confirm. It sends no network traffic.

Files:

- It writes `~/.config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf`, its own file: when you add, change or remove a surround profile, at most once per second while you change the equalizer, before a restart you confirmed (a file you deleted stays deleted), after a scan (also at start) that finds another headset connected than the one the file was written for (it then rewrites the file for that headset, and PipeWire loads it only after you restart the audio), and when TuxGear quits with an equalizer change not written yet. A surround profile is written into it only when its WAV file passes the check (RIFF/WAVE, PCM or float, 14 channels).
- It stores the sound settings in `~/.config/tuxgear/profiles.json`.
- It touches no other file for writing. The WAV files you chose are opened for reading. [Files](#files) lists every file TuxGear writes.

Commands (run with a time limit, never through a shell, off the window's thread):

- `pactl` and `pw-dump` to find the headset's sink (the A50 X Game sink, else a Logitech USB output), the default sink and TuxGear's running outputs. These read-only checks run after each device scan, including at start, and after a restart.
- `pw-cli` to set equalizer values live on TuxGear's own filter nodes (found with `pw-dump` first).
- `pactl` to set the default sink and to move running streams to the output you picked. Only streams that play on the headset's sink or on a TuxGear output are moved. Streams on other outputs, streams on the exception list (Discord by default) and TuxGear's own filter streams stay where they are.
- `systemctl --user restart pipewire pipewire-pulse wireplumber`, only after you confirm a dialog that says the sound stops for a moment and Discord needs a restart. Afterwards TuxGear waits up to 10 seconds for the sinks to come back. If a TuxGear output was the default before, it sets that output as the default again and moves streams the same way as above, only those on the headset's sink or on a TuxGear output.

## Files

TuxGear writes only these files. `~/.config` stands for `$XDG_CONFIG_HOME` when that is set, as PipeWire does it. PipeWire runs as a systemd user service: if `XDG_CONFIG_HOME` is set only in your shell or session and not in `systemctl --user show-environment`, PipeWire keeps reading `~/.config/pipewire` and does not load the TuxGear sound setup.

- `~/.config/tuxgear/profiles.json` (mode 0600): per mouse its unit id (an id unique to that mouse), its profiles, the active profile and the analog button values saved for "Mouse profile"; the "Load the saved profile when the mouse connects" setting; the last headset values; and the sound settings, including the paths of your WAV files. Check it before you paste it into an issue. It is written through a temporary file `.profiles-*` in the same folder and `os.replace`. TuxGear creates the folder if it is missing. A file that cannot be read is never overwritten.
- `~/.config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf` (mode 0600), see [Sound](#sound). It is written through a temporary file `.tuxgear-sound-*` in the same folder and `os.replace`. TuxGear creates `pipewire.conf.d` (and the folders above it) if it is missing.
- The single-instance lock file `tuxgear-<uid>.lock` and socket `tuxgear-<uid>` of `tuxgear app` and `tuxgear tray`, in `$XDG_RUNTIME_DIR`, or in the temporary folder (`$TMPDIR`, usually `/tmp`) when `$XDG_RUNTIME_DIR` is not set or not a folder. The lock file exists only while TuxGear starts. Only your user can connect to the socket. A socket left over from a crash is removed before a new one is created.

Read-only checks: the Settings page reads `/proc/*/cmdline` to see whether Solaar runs, and checks whether `70-tuxgear.rules` or Solaar's `42-logitech-unify-permissions.rules` exists in `/etc/udev/rules.d` or `/usr/lib/udev/rules.d`. Both checks run each time the page is shown. Devices are listed from `/sys/class/hidraw` and `/sys/class/power_supply`.

## What the udev rule grants

`packaging/70-tuxgear.rules` adds the `uaccess` tag to the hidraw nodes of every Logitech USB device (vendor ID 046d) and every Logitech Bluetooth HID device (bus 0005, vendor 046D). The logged-in user can then open those nodes for reading and writing without root (writing is needed to send the battery query, the mouse settings and the headset settings).

The rule matches USB devices with `ATTRS`, which looks at the USB parent device, and Bluetooth devices with `KERNELS`, which looks at the Bluetooth device. It therefore tags every hidraw interface of a Logitech USB device and of every device paired to a receiver, not only the HID++ interface. That includes the keyboard and mouse input interface. As a result:

- Any process the logged-in user runs can read raw input from those devices, for example keystrokes typed on a wireless keyboard paired to a Logitech receiver.
- Any such process can send arbitrary HID++ or vendor commands to those devices, including commands that change settings. TuxGear itself sends only the commands listed above.

Solaar's own udev rules grant comparable access. The rule grants nothing for devices of other vendors and makes no group or mode changes. Access that was already granted stays until the device is replugged or the user logs in again, also after the rule is removed. The file is generated by `scripts/gen_udev.py`, and a test checks the file matches the generator.

## Reporting a vulnerability

Please do not open a public issue for security problems.
Report them privately through GitHub's private security advisory form of this repository (Security tab, "Report a vulnerability").
