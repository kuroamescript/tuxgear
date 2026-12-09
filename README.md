# TuxGear

Show the battery levels of Logitech devices on Linux.

Linux has no G Hub. The kernel and Solaar already cover many HID++ devices, but there is no single place to see how much charge your Logitech mice, keyboards and headsets have left. TuxGear collects them in one window, one tray icon and one command line tool. For Logitech HID++ mice it also lets you change DPI, lift-off distance and analog button settings, and keep them in profiles. For the A50 X headset it sets the sidetone, the microphone noise filter and the brightness of the base station.

I built TuxGear for myself, for my own Logitech headset. Once it worked, I thought it might be useful to others in the community too, so I'm sharing it.

![The TuxGear window: the devices in a sidebar, and the page of an A50 X headset with its battery and its sound, microphone and lighting settings](.github/screenshot.png)

## Install

```sh
git clone https://github.com/kuroamescript/tuxgear.git
cd tuxgear
./install.sh
```

Run it as your normal user, not with `sudo`. The installer asks before every step that needs `sudo` (udev rule) or writes outside the install directory (autostart, application menu entry).

Quit TuxGear before you run `./install.sh --uninstall`. It asks before removing each part: the program, the udev rule, the autostart file, the menu entry and the sound setup (`~/.config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf`). The sound setup stays active until PipeWire restarts or you log in again. Your settings in `~/.config/tuxgear/` stay; delete that folder by hand if you no longer need them.

Or install it yourself (needs [pipx](https://pipx.pypa.io/)):

```sh
pipx install '.[tray]'
```

Then install the [udev rule](#udev-rule) yourself. Without the `tray` extra there are no dependencies beyond Python 3.11 or newer.

## Usage

```sh
tuxgear                 # battery of every detected device
tuxgear --json          # the same as JSON, for scripts
tuxgear app             # window and tray icon in one process
tuxgear tray            # tray icon only (the window opens from the tray menu)
tuxgear probe           # print device information for a bug report
tuxgear --version       # print the version
```

`tuxgear app` and `tuxgear tray` share one running instance: starting either one again brings the existing window to the front instead of starting a second copy. If a TuxGear tray from an older version is still running, quit it from its menu and start it again.

The window has its own dark look, the same on every desktop; it does not take the colours of your desktop theme. The sidebar lists every found device with its name and battery percent; a headset or mouse also gets a small icon. Pick a device to open its page: a card with its name, status and battery, then its settings as plain sections. A device without a battery value gets a hint for the next step. "Search again" at the bottom of the sidebar reads the devices again and goes back to the device pages, and "Settings" opens the settings page.

At the bottom of each device page, "Technical details" is closed at first. Open it for the verification level, the source, the USB ID and, for mice, whether the settings are verified and the report rate. Closing the window hides it and the tray keeps running; "Quit" in the tray menu exits. The installer can add an application menu entry that runs `tuxgear app`; autostart still starts only the tray.

`--experimental` (and the matching tray option, and "Allow changes on untested devices" on the Settings page) allows changing settings on devices that were not tested yet. This version ships no experimental battery drivers. Set `TUXGEAR_DEBUG=1` to print a debug log, for example when a device shows "no response".

## Language

TuxGear follows the system language: German when it is German, English otherwise. "Language" on the Settings page chooses Deutsch or English instead; "Restart TuxGear" there applies it. The terminal commands (`tuxgear`, `tuxgear probe`) are always English.

## Mouse settings and profiles

The page of a mouse with adjustable settings has a profile row and two sections:

- Profile: the profile that is active. Pick another to apply it. The "⋯" menu next to it has "New profile" (from the mouse's current values) and the submenus "Rename", "Duplicate" and "Delete", each listing your saved profiles.
- Sensitivity (DPI): up to five DPI stages (pick, add, remove, or change the value of the selected stage) and the lift-off height (medium or high). The report rate is shown under "Technical details" and not changed.
- Buttons: actuation point, rapid trigger and haptics of the left and right button, for mice that have them.

On a mouse that was not tested, a note says so and changes are blocked until you press "Allow changes". That turns on "Allow changes on untested devices" from the Settings page. The [supported devices](#supported-devices) table lists the verified ones.

Profiles are named sets of these settings, one list per mouse. "Mouse profile" is always the first entry. It means the mouse's own stored settings and is the way back: picking it, or deleting the active profile, returns the mouse to its own stored settings (onboard profile 1, with the analog button values it had when TuxGear first saw it). For a mouse without onboard memory it means the default DPI the mouse reports. Profiles are stored in `~/.config/tuxgear/profiles.json`. A damaged file is never overwritten.

Settings you apply live in the mouse's working memory and are lost when the mouse is switched off. With "Load the saved profile when the mouse connects" turned on (Settings page), TuxGear applies the saved profile again each time the mouse connects. Without TuxGear the mouse uses its own stored profile.

If Solaar runs at the same time, it resets the mouse to its own values when the mouse connects, so the two fight over the settings. The Settings page warns when it sees Solaar running.

## Headset settings

The A50 X page has these sections for the base station (the sound section is described under [Sound](#sound)):

- Microphone: "Hear your own voice" (the sidetone), Off or 1 to 6, and the noise filter, Off, Night, Home or Tournament.
- Lighting: the brightness of the base station, Off, 25 %, 50 %, 75 % or 100 %.

TuxGear sends a value only when you click an option. It never sends a setting in the background or at start. The base station keeps the sidetone and the brightness itself, also after you switch the headset off and after you unplug the base.

A headset that HeadsetControl supports gets "Hear your own voice" (Off or 1 to 6) and "Light" (Off or On), each only when HeadsetControl says the headset has it. These headsets count as untested: the options stay off until you turn on "Allow changes on untested devices" (or click "Allow changes" on the page). TuxGear then runs `headsetcontrol` with `-s` or `-l` once per click, and shows the change only when HeadsetControl reports success.

The base cannot tell TuxGear its current values. The window shows the value you last set in TuxGear and "unknown" until you set one. These values are stored in `~/.config/tuxgear/profiles.json`. If you change a setting somewhere else, the window does not notice. If the base does not confirm a change, the window says so and nothing is saved. Reading the battery works as before.

The noise filter levels come from the A50 Gen 5, which uses the same commands. The A50 X base confirms each level, but the effect has not been checked by ear yet.

## Sound

The "Sound" section works with every Logitech USB headset that shows up as an audio output, and it is the first section on that headset's page. It shows up only while such an output exists and `pw-cli`, `pw-dump`, `pactl` and `systemctl` are installed. A headset that TuxGear cannot read otherwise gets a page of its own with only the Sound section. One headset at a time: the A50 X (its Game channel) first, else the first Logitech USB output by name. The A50 X Chat channel is never used. An A50 X that Linux shows with one plain output (no "Game" and "Chat" split) uses that output. When another headset takes over, TuxGear writes the sound setup for it and asks you to restart the audio from the window.

- Surround: one button per surround profile, "EQ only" (the equalizer without surround) and "Off" (the headset's output as it is).
- Equalizer: a preset (Neutral, Game, Movie, Music, Voice, Bass) or "Own values". The preamp (-15 to +3 dB) and the ten bands from 32 Hz to 16 kHz (-12 to +12 dB) show only for "Own values". A change is heard when you let go of the slider. Moving a slider switches to "Own values".

"Set up surround", below the surround buttons, opens a window with the rest:

- Surround profiles: a name (up to 32 characters) and a WAV file of your own. The file must be a 14-channel HeSuVi file. TuxGear checks it and says why when it cannot use it, also when the file has gone missing later.
- Exceptions: programs that keep their output when you switch the surround output. Discord is on the list by default.
- Restart audio: a new, changed or removed surround profile needs a PipeWire restart. TuxGear asks first. The sound stops for a moment, and you restart Discord afterwards.

TuxGear ships no HRIR files. Get 14-channel WAV files from the [HeSuVi project](https://sourceforge.net/projects/hesuvi/) or another source you trust. HeSuVi ships them in the `hrir/` folder inside its Windows installer (`HeSuVi_2.0.0.1.exe`), which you can extract with 7-Zip. Your settings are stored in `~/.config/tuxgear/profiles.json`. The sound setup is written to `~/.config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf`. With `$XDG_CONFIG_HOME` set, both are in that folder instead of `~/.config`, as for PipeWire. PipeWire runs as a systemd user service: if `XDG_CONFIG_HOME` is set only in your shell or session and not in `systemctl --user show-environment`, PipeWire keeps reading `~/.config/pipewire` and does not load the TuxGear sound setup. [SECURITY.md](SECURITY.md) lists what runs and when.

## udev rule

Batteries the kernel reports need no rule. The A50 X driver, the HID++ fallback, the mouse settings and the headset settings talk to the device's hidraw node, which is usually only accessible to root; without the rule they show "no permission". `install.sh` offers to install the rule. To install it yourself:

```sh
sudo install -m 644 packaging/70-tuxgear.rules /etc/udev/rules.d/70-tuxgear.rules
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw
```

To remove it, delete `/etc/udev/rules.d/70-tuxgear.rules` and run the two `udevadm` commands again. Access that was already granted stays until you replug the device or log in again, also after uninstalling. Read [SECURITY.md](SECURITY.md) first: the rule covers every Logitech USB and Bluetooth device, including the keyboard and mouse input of devices paired to a receiver.

After an update, install the rule again with the same commands: the rule now covers every Logitech USB and Bluetooth device, not only the listed receivers.

## Supported devices

| Device | VID:PID | Driver | Tier |
| --- | --- | --- | --- |
| Logitech A50 X (battery) | 046d:0b0b | astro_a50x | verified |
| Logitech A50 X (sidetone and brightness) | 046d:0b0b | astro_a50x | verified |
| Logitech A50 X (microphone noise filter) | 046d:0b0b | astro_a50x | documented |
| Logitech PRO X2 SUPERSTRIKE (mouse settings: DPI stages, lift-off, analog buttons) | 046d:40bd via receiver 046d:c54d | hidpp mouse settings | verified |
| Logitech HID++ mice with adjustable DPI (0x2201): DPI stages, no lift-off | via receiver or cable | hidpp mouse settings | documented |
| Logitech headsets supported by HeadsetControl (battery, sidetone, lights) | any Logitech USB ID | headsetcontrol | documented |
| Logitech HID++ 2.0 mice/keyboards (via kernel `power_supply` or the `hidpp` fallback) | receivers bound to the `logitech-djreceiver` driver, or 046d:c52b, c548, c54d, c539, c53a | hidpp | documented |
| Logitech Bluetooth HID++ devices (battery through the kernel `power_supply`) | any Logitech Bluetooth ID | kernel | documented |

Devices the kernel already reports are read through `power_supply`. The PRO X2 SUPERSTRIKE on a Lightspeed receiver was read this way on the author's machine.

Headsets other than the A50 X are read through [HeadsetControl](https://github.com/Sapd/HeadsetControl), an optional program: install it and TuxGear shows the battery of every Logitech USB headset it supports. It was tested with version 4.3, older versions are ignored, and devices of other brands are never asked.

Tiers: **verified** means tested on real hardware by the author, **documented** means implemented from public protocol documentation, **reported** means implemented from a user's report and not tested by the author.

## Report a device

Is your device missing or shows a wrong value? Run `tuxgear probe` and paste its output into a [GitHub issue](https://github.com/kuroamescript/tuxgear/issues). The command sends nothing to devices and nothing anywhere else.

## Known limitations

- When a receiver exposes no hidraw node for its paired devices, the HID++ fallback reads only the first answering paired device and labels it with the receiver's name.
- Each device call is capped at 0.25 s, so very slow devices may show "no response".
- A hung device can delay process exit by a few seconds.
- The tray needs a StatusNotifier host (GNOME needs the AppIndicator extension).
- Without a system tray there is no Quit entry, so the window quits when it is closed.
- Where hidraw nodes are not readable by the logged-in user, the status is "no permission"; the [udev rule](#udev-rule) fixes that. Devices the rule does not cover (other vendors) are not shown in that case.
- Devices that are switched off or out of range show "no response".
- Mouse settings only work on Logitech HID++ mice. The report rate is shown but not changed, because the tested mouse accepted the command without changing the rate. Lift-off offers medium and high only.
- Headset settings cannot be read back from the base station, so the window may differ from the real value if you changed it elsewhere.
- Mouse settings are lost when the mouse is switched off. TuxGear applies them again on the next connect, but only while it is running, "Load the saved profile when the mouse connects" is on, a saved profile is active, and the mouse is verified or "Allow changes on untested devices" is on.
- Sound works only with a Logitech USB headset, one at a time, and with PipeWire. A Logitech USB speaker counts as a headset. Without `pw-cli`, `pw-dump`, `pactl` or `systemctl` the Sound section is hidden.
- HeadsetControl can take up to 5 seconds per call, so a search can take a while when a Logitech USB headset does not answer.
- When you switch to another headset and restart TuxGear before the audio, the restart prompt is not shown again: restart the audio from the Sound section.
- Changing the surround profiles needs a PipeWire restart, which cuts Discord's audio until you restart Discord.
- TuxGear does not remap buttons or record macros. The PRO X2 SUPERSTRIKE has no HID++ feature to remap its own buttons, so this has to happen in the Linux input system: use [input-remapper](https://github.com/sezanzeb/input-remapper). TuxGear does not touch the input devices that input-remapper uses.

See [SECURITY.md](SECURITY.md) for what TuxGear sends and writes to devices and what the udev rule grants.

## License

MIT. TuxGear is an independent project and is not affiliated with or endorsed by Logitech. Logitech and G HUB are trademarks of Logitech.
