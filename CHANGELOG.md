# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.1] - 2026-12-09

### Fixed
- Clicking "EQ only" or a surround output for the first time, before any sound setup existed, only said "This output is not running yet. Restart the audio first." and offered no restart. TuxGear now writes the sound setup first, so "Set up surround" shows the restart, and the message now says where to click.
- The Sound section (surround and equalizer) now also shows for an A50 X that has only the one output Linux creates by default. Before, it appeared only after you split the headset into "Game" and "Chat" outputs yourself. On a headset without that split, the headset's Game/Voice balance knob does not affect the Sound section's output.
- Dialog buttons (Yes, No, Cancel) now use the language chosen in TuxGear. On KDE Plasma they used to follow the desktop language, so an English TuxGear on a German desktop showed "Ja" and "Nein".
- A Logitech receiver that now and then refuses a request no longer shows "The mouse is not reachable ([Errno 32] Broken pipe)". TuxGear now says the mouse did not answer and tries again with the next scan. The refusal is written to the log with the device path.

## [0.2.0] - 2026-12-05

### Added
- "Language" on the Settings page chooses Deutsch, English or the system language. The change shows after a restart that a button on the page offers.
- A page for every device that has a battery reading or settings (a mouse, a headset). A mouse without a battery reading (for example on a cable) gets its own page and says "No battery reported". Two mice with the same name get two pages, the second named "(2)". A device that is reachable two ways, such as through the receiver and by cable, shows once.
- DPI settings for older Logitech mice (HID++ 0x2201) and for mice without onboard profiles. Such a mouse gets its saved profile when TuxGear starts or finds it again, and "Mouse profile" sets its default DPI.
- Logitech headsets that the optional HeadsetControl program supports show their battery. Without HeadsetControl, or with a version older than 4.x, nothing changes. `tuxgear probe` names the installed HeadsetControl version.
- "Hear your own voice" and "Light" (on or off) for those headsets, each only when HeadsetControl reports it. They need "Allow changes on untested devices", and TuxGear writes only when you click.
- Equalizer and surround work with every Logitech USB headset that shows up as an audio output, not only the A50 X. One headset at a time, the A50 X first, else the first by name. When another headset takes over, TuxGear writes its sound setup anew and asks you to restart the audio.

### Security
- The udev rule now covers every Logitech USB and Bluetooth device, not only the listed receivers and headset, so any new Logitech device can be read and set up without changing the rule again. This includes the keyboard and mouse input of Logitech devices. After an update, install the rule again (see README, "udev rule").

### Changed
- Receivers are recognised by their kernel driver, so a receiver model that is not in the list yet is searched for mice too.
- Window: the sidebar now lists your devices with their battery, and each device has its own page. The Overview, Audio and Profiles pages are gone. "Search again" and "Settings" sit at the bottom of the sidebar; "Search again" replaces "Refresh".
- A mouse page has a profile row, "Sensitivity (DPI)" and "Buttons". The profile menu ("⋯") has "New profile" and the submenus "Rename", "Duplicate" and "Delete", each listing your saved profiles.
- A headset page has "Sound", "Microphone" and "Lighting". Surround profiles, exceptions and the audio restart moved into a window that "Set up surround" opens.
- Equalizer presets are options like the others. The preamp and the ten bands show only for "Own values".
- Settings that only a developer needs (verification level, source, USB ID, report rate) are under "Technical details", closed at first, at the bottom of each device page.
- Plainer labels: "Hear your own voice" for the sidetone, "Allow changes on untested devices" for "Experimental drivers" (also in the tray menu), and "Load the saved profile when the mouse connects". A device that was not tested shows a note with an "Allow changes" button. Problem lines use the same words, for example "lift-off height" and "Buttons".

### Fixed
- The command line shows "no battery reported" and "charging (level not reported)" for headsets read through HeadsetControl instead of the raw words "no_battery" and "charging".

## [0.1.0] - 2026-12-02

### Added
- A50 X, Audio tab (the first tab under the headset's card, shown when PipeWire runs and the A50 X Game channel is found): switch between your surround profiles, "EQ only" (equalizer without surround) and "Off" (the Game channel as it is). Pick an equalizer preset (Neutral, Game, Movie, Music, Voice, Bass) or set the ten bands from 32 Hz to 16 kHz yourself (−12 to +12 dB in 0.5 dB steps) and the preamp (−15 to +3 dB); moving a slider makes it "Custom". A change is heard as soon as you let go of the slider, without restarting the audio. While a surround profile is on, a line reminds you to pick 7.1 or surround output in games, not headphones. If the audio system refuses a change, the slider goes back and a line above says why.
- A50 X, Audio page in the sidebar (between Overview and Profiles, shown together with the Audio tab): add surround profiles from your own HeSuVi WAV files (14 channels, names up to 32 characters), give a profile another file or remove it, and edit the exceptions, the programs that keep their output when you switch the surround output (Discord by default). A name or file that cannot be used is explained on the page, also for a stored profile whose file is gone. When a change needs it, "Restart audio" restarts PipeWire after you confirm: the sound stops for a moment, and Discord needs a restart afterwards.
- A50 X settings in the window, in two tabs under the headset's card: Microphone sets the sidetone (Off, 1 to 6) and the noise filter (Off, Night, Home, Tournament; the levels come from the A50 Gen 5, the A50 X base confirms them, but the effect is not checked by ear yet), Lighting sets the brightness of the base station (Off, 25 %, 50 %, 75 %, 100 %). A value is written only when you click it. The base station does not report these values, so the window shows "unknown" until you set one, and after that the value you last set in TuxGear. If the base station does not confirm a change, the selection goes back and a line above the options says so.
- The settings of the Logitech PRO X2 SUPERSTRIKE (DPI stages, lift-off, analog buttons) are verified on the device and work without "Experimental drivers".
- Window, Profiles page: the saved profiles of each mouse. Create a profile from the mouse's current values, rename, duplicate, delete (it asks first) and activate profiles. "Mouse profile" is always listed first and cannot be renamed or deleted; deleting the active profile returns the mouse to its own settings. The overview follows every change at once.
- Window, Settings page: "Experimental drivers" (in step with the tray menu) and "Apply the profile when the mouse connects". It warns when Solaar is running, because Solaar resets the mouse when it connects, and when no permission rule for Logitech receivers is installed. A profile file that cannot be read or written is named with its path and what to do about it, on the Profiles page as well.
- Window: a sidebar with Overview, Profiles and Settings. The overview shows one column per device: a card with the device icon, its status and battery, and for a mouse with adjustable settings those settings in tabs below the card.
- Mouse settings in the window for Logitech HID++ mice that offer them: up to five DPI stages (pick, add, remove, or change the value of the selected stage, limited to the values the mouse accepts), lift-off distance, and actuation point, rapid trigger and haptics of the analog buttons. The report rate is shown but not changed. The mouse's card lists your saved profiles; "Mouse profile" returns the mouse to its own settings. Until a mouse is verified, changing settings needs "Experimental drivers". When the mouse refuses a value or does not answer, the line appears above its settings.
- Window (`tuxgear app`): all found devices side by side with battery bar, status, verification level, source and USB ID, and a hint when a device has no battery value. More devices than fit scroll with the mouse wheel or PageUp, PageDown, Home and End. A scan error can be selected with the mouse to copy it into a bug report; screen readers hear the battery value as shown, including the "~" of an approximate one. On Wayland the window shows the TuxGear icon and belongs to its menu entry.
- A second `tuxgear app` or `tuxgear tray` brings the existing window to the front instead of starting another one. If a TuxGear tray from an older version is still running, quit it from its menu and start it again.
- Tray: "Open window" menu entry; a click on the tray icon opens the window.
- Installer: optional application menu entry (`packaging/tuxgear.desktop`), removed again by `--uninstall`.
- Command line: `tuxgear` prints the battery level of your Logitech devices; `--json` for scripts, `--version`, and `TUXGEAR_DEBUG=1` for a debug log. `--experimental` only affects the window and tray (it allows changing settings on mice that are not verified yet); on the plain command line it changes nothing.
- Battery levels of Logitech devices that the Linux kernel already reports (for example wireless mice, keyboards and headsets). Devices that are switched off or out of range show "no response" instead of an old value; devices that only report a level (full, low, ...) show an approximate percent.
- Battery level of the Logitech A50 X headset (verified).
- Fallback for other Logitech devices that speak HID++ 2.0 (documented: built from public protocol documentation, not tested on hardware). Each device paired to a receiver is read once under its own name; devices without a battery are not shown.
- `tuxgear probe` prints device information to paste into a GitHub issue to get your device supported. It only reads and sends nothing.
- Tray icon showing the lowest battery level, with a menu listing every device, an option for experimental drivers (it allows changing settings on mice that are not verified yet), and German translation (`tuxgear tray`).
- Installer (`install.sh`, with `--uninstall` and `--help`) that sets up TuxGear, an optional udev rule for non-root access to the supported devices, and optional tray autostart. It asks before every step and refuses to run as root or with `sudo`. If the path to the program contains a character a desktop file cannot hold safely (`"`, `` ` ``, `$`, `\`, `%`), it skips autostart and the menu entry. `--uninstall` also removes the sound setup file and keeps your settings in `~/.config/tuxgear/`. It replaces or removes `~/.local/bin/tuxgear` only when it is the installer's own link, or after asking.
- `packaging/70-tuxgear.rules`: udev rule limited to the supported Logitech devices.

### Improved
- Qt's own dialog buttons (Yes, No, Cancel and so on) are shown in German.
- A50 X, Microphone and Lighting tabs: screen readers read the line under the options together with each option ("unknown", or that the shown value was last set in TuxGear).

### Changed
- New window design: one dark look on every desktop, a sidebar with the version, device cards with a drawing of the headset or mouse and a small battery that turns amber at 20 % and below, options as rows of buttons, the equalizer preset as a list and a dB scale beside the bands. The window can no longer be made smaller than 644 × 420 pixels.
- TuxGear no longer only reads. On a click it writes the mouse setting you changed (DPI, lift-off, analog buttons, and the onboard profile mode to switch to host mode and back). In the background it writes only your saved active profile, when the mouse connects or TuxGear starts and "Apply the profile when the mouse connects" is on. Quitting writes nothing. Every write is read back. SECURITY.md and the README list exactly what is written.

### Security
- Sound: TuxGear writes only `~/.config/pipewire/pipewire.conf.d/61-tuxgear-sound.conf` (under `$XDG_CONFIG_HOME` when it is set, where PipeWire looks too). It runs `pw-dump`, `pw-cli` and `pactl`, and `systemctl --user restart pipewire pipewire-pulse wireplumber` only after you confirm. Read-only checks (`pw-dump`, `pactl`) run after each device scan. Changes run only when you click, the restart only after you confirm. Nothing uses the network. SECURITY.md lists it.
- The A50 X base station is written only on a click and only with three fixed commands: `0x0F` (brightness), `0x09` (sidetone) and `0x14` (noise filter, only 0, 1, 2 and 4). Any other command or value is refused before it is sent, each write needs the base's confirmation, and the device path is checked before each write. Nothing is written in the background. SECURITY.md lists them.
- Writes to a mouse go through a fixed allow list of commands (features 0x2202, 0x8100 and 0x1B0C, one or two functions each; the report rate is never written). Every other command is refused before it is sent. Onboard profile memory, device reset and firmware are never written.
- Writing is limited to verified mice; other mice need "Experimental drivers". "Mouse profile" always works as the way back.
- `profiles.json` is created with mode 0600, and a damaged file is never overwritten.

### Fixed
- A mouse that is switched off or out of range keeps its column and its profiles. Its settings are greyed out with a hint until it answers again; profiles can still be renamed, duplicated and deleted. It disappears only when its receiver is unplugged.
- When applying a profile in the background fails, the tray tooltip names the mouse and the problem until the mouse confirms a change again.
- A mouse that was replugged or switched off and on without TuxGear seeing it gets its active profile again at the next refresh, instead of the window showing the profile while the mouse runs its own values.
- Quitting while a scan is running no longer crashes.
- Without a system tray, closing the window quits the app (there is no tray menu to quit it from).
- A failed scan no longer hides the last good values in the window; the error text is shown above them.
- A failed device scan is shown as an error in the tray instead of 'No devices found'.
- A mouse is found even when another slot of the same receiver fails.
- Another device that takes over a known mouse's place on the receiver never receives that mouse's profile or settings; the mouse counts as not answering until it is found again. When the new device connects, it gets its own profile at once.
- The regular refresh waits while a change is being written to the mouse, so it no longer shows the values from before the change or applies the profile a second time.
- Renaming the active profile while a change is on its way to the mouse no longer loses that change.
- When the mouse refuses a change, a newer change made meanwhile stays shown until the mouse answers it.
- The regular refresh no longer resets a mouse setting you just picked while the mouse has not confirmed it yet.
- Battery checks, mouse discovery and mouse settings on the same receiver no longer take each other's answers.
- A device that is just being plugged in no longer shows "no permission" until the next refresh: TuxGear tries it once more a second later. Devices that were plugged in earlier get no second try, so a refresh without the udev rule stays fast.
- The tray tooltip no longer keeps the problem line of a mouse that is gone (its receiver was unplugged).
- A profile file that cannot be read is reported as "cannot be read" instead of "cannot be saved".
- When the mouse reports a lift-off distance that TuxGear does not offer (for example "low"), the lift-off setting is hidden instead of showing "medium".
- The Settings page also warns about Solaar when Solaar's Python runs with extra options.

### Performance
- Audio: moving an equalizer slider saves your sound settings at most once per second, together with the audio config, instead of on every change. Surround WAV files are no longer checked again on every change.
