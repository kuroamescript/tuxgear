"""Tiny translation helper: English source texts, German translations. No Qt here."""
import os

STRINGS: dict[str, str] = {
    "No devices found": "Keine Geräte gefunden",
    "Scan failed": "Suche fehlgeschlagen",
    "Quit": "Beenden",
    "Open window": "Fenster öffnen",
    "no response": "keine Antwort",
    "no permission": "keine Berechtigung",
    "disabled": "deaktiviert",
    "No battery reported": "Meldet keinen Akku",
    "charging": "lädt",
    "verified": "verifiziert",
    "documented": "dokumentiert",
    "reported": "gemeldet",
    "OK": "OK",
    "TuxGear": "TuxGear",
    "Devices": "Geräte",
    "Reading devices …": "Lese Geräte …",
    "No Logitech device found. Connect a device or run \"tuxgear probe\".":
        "Kein Logitech-Gerät gefunden. Gerät anschließen oder „tuxgear probe“ ausführen.",
    "Try again with Search again.": "Mit Neu suchen erneut versuchen.",
    "Search again": "Neu suchen",
    "No permission to open the device. Install the udev rule, see README.":
        "Keine Berechtigung zum Öffnen des Geräts. udev-Regel installieren, siehe README.",
    "The device did not answer. Switch it on, wake it and search again.":
        "Das Gerät hat nicht geantwortet. Einschalten, aufwecken und neu suchen.",
    "This model has not been tested with TuxGear. Changes are blocked until you allow them.":
        "Dieses Modell wurde mit TuxGear nicht getestet. Änderungen sind gesperrt, bis du sie erlaubst.",
    "Allow changes": "Änderungen erlauben",
    "Technical details": "Technische Details",
    "Settings verification": "Prüfstufe Einstellungen",
    "untested": "ungetestet",
    "Report rate": "Abtastrate",
    "Battery": "Akku",
    "Verification": "Prüfstufe",
    "Source": "Quelle",
    "USB ID": "USB-ID",
    "low": "niedrig",
    "medium": "mittel",
    "high": "hoch",
    "onboard mode": "Onboard-Modus",
    "Host mode": "Host-Modus",
    "host mode": "Host-Modus",
    "{mode}, onboard profile {n}": "{mode}, Onboard-Profil {n}",
    "DPI and lift-off height": "DPI und Abhebehöhe",
    "Left button": "Linke Taste",
    "Right button": "Rechte Taste",
    "{x} DPI, lift-off height {lod}": "{x} DPI, Abhebehöhe {lod}",
    "actuation {a}, rapid trigger {r}, haptics {h}": "Auslösepunkt {a}, Rapid Trigger {r}, Haptik {h}",
    "{setting}: the mouse reports {value}.": "{setting}: Die Maus meldet {value}.",
    "{setting}: the mouse refused the value (HID++ error 0x{code:02X}).":
        "{setting}: Die Maus hat den Wert abgelehnt (HID++-Fehler 0x{code:02X}).",
    "{setting}: the mouse does not support this value.": "{setting}: Die Maus unterstützt diesen Wert nicht.",
    "The mouse did not answer.": "Die Maus hat nicht geantwortet.",
    "The mouse is not reachable ({error}).": "Die Maus ist nicht erreichbar ({error}).",
    "{setting}: the mouse could not be read (HID++ error 0x{code:02X}).":
        "{setting}: Die Maus konnte nicht gelesen werden (HID++-Fehler 0x{code:02X}).",
    "Own profile": "Eigenes Profil",
    "New profile \"{name}\" created. Go back with Mouse profile.":
        "Neues Profil „{name}“ angelegt. Zurück über Profil der Maus.",
    "Changing settings on this mouse needs \"Allow changes on untested devices\".":
        "Zum Ändern der Einstellungen dieser Maus „Ungetestete Geräte ändern erlauben“ einschalten.",
    "The mouse refused the request (HID++ error 0x{code:02X}).":
        "Die Maus hat die Anfrage abgelehnt (HID++-Fehler 0x{code:02X}).",
    "The mouse reports {value}.": "Die Maus meldet {value}.",
    "There is no profile \"{name}\".": "Es gibt kein Profil „{name}“.",
    "TuxGear does not send this command ({error}).": "TuxGear sendet diesen Befehl nicht ({error}).",
    "The mouse sent a value TuxGear cannot use ({error}).":
        "Die Maus hat einen Wert gesendet, den TuxGear nicht verwenden kann ({error}).",
    "Settings": "Einstellungen",
    "Connected": "Verbunden",
    "The mouse does not answer. Switch it on or move it.":
        "Die Maus antwortet nicht. Einschalten oder näher an den Empfänger bringen.",
    "Profile": "Profil",
    "Profile actions": "Profilaktionen",
    "Saved as \"{name}\". Pick it under Profile to use it.":
        "Als „{name}“ gespeichert. Unter Profil auswählen, um es zu benutzen.",
    "Mouse profile": "Profil der Maus",
    "DPI": "DPI",
    "Add stage": "Stufe hinzufügen",
    "Remove stage": "Stufe entfernen",
    "Sensitivity (DPI)": "Empfindlichkeit (DPI)",
    "Buttons": "Tasten",
    "Lift-off height": "Abhebehöhe",
    "DPI of this stage": "DPI dieser Stufe",
    "How high you can lift the mouse before it stops tracking.":
        "Wie hoch du die Maus anheben kannst, bevor sie nicht mehr reagiert.",
    "How far you press the button before it clicks.": "Wie weit du die Taste drückst, bis sie klickt.",
    "How far the button rises before it can click again.":
        "Wie weit die Taste zurückgeht, bis sie wieder klicken kann.",
    "How strong the click feels.": "Wie stark sich der Klick anfühlt.",
    "Actuation point": "Auslösepunkt",
    "Rapid trigger": "Rapid Trigger",
    "Haptics": "Haptik",
    "New profile": "Neues Profil",
    "Rename": "Umbenennen",
    "Duplicate": "Duplizieren",
    "Delete": "Löschen",
    "Name": "Name",
    "Rename profile": "Profil umbenennen",
    "Delete profile": "Profil löschen",
    "Delete the profile \"{name}\"?": "Profil „{name}“ löschen?",
    "Delete the active profile \"{name}\"? The mouse goes back to its own settings (Mouse profile).":
        "Aktives Profil „{name}“ löschen? Die Maus kehrt zu ihren eigenen Einstellungen zurück (Profil der Maus).",
    "The name must not be empty.": "Der Name darf nicht leer sein.",
    "The name \"{name}\" is reserved for the mouse's own settings.":
        "Der Name „{name}“ ist für die eigenen Einstellungen der Maus reserviert.",
    "Nothing was changed: the profile was removed meanwhile or the name is taken.":
        "Es wurde nichts geändert: Das Profil wurde inzwischen entfernt oder der Name ist vergeben.",
    "There is already a profile \"{name}\".": "Es gibt schon ein Profil „{name}“.",
    "Load the saved profile when the mouse connects": "Gespeichertes Profil laden, wenn sich die Maus verbindet",
    "Allow changes on untested devices": "Ungetestete Geräte ändern erlauben",
    "TuxGear changes settings only on devices that were tested. Turn this on to try it on other models.":
        "TuxGear ändert Einstellungen nur an getesteten Geräten. Schalte das ein, um es mit anderen Modellen zu "
        "versuchen.",
    "Profiles cannot be saved: {error}. TuxGear does not change this file. Fix or remove it, then restart "
    "TuxGear.": "Profile können nicht gespeichert werden: {error}. TuxGear ändert diese Datei nicht. "
                "Datei reparieren oder entfernen, dann TuxGear neu starten.",
    "Profiles cannot be read: {error}. TuxGear does not change this file. Fix or remove it, then restart "
    "TuxGear.": "Profile können nicht gelesen werden: {error}. TuxGear ändert diese Datei nicht. "
                "Datei reparieren oder entfernen, dann TuxGear neu starten.",
    "{mouse} was disconnected meanwhile. Nothing was changed.":
        "{mouse} wurde inzwischen getrennt. Es wurde nichts geändert.",
    "Solaar is running and resets the mouse to its own values when it connects.":
        "Solaar läuft und setzt die Maus beim Verbinden auf seine eigenen Werte zurück.",
    "No permission rule for Logitech receivers is installed. Run install.sh, see README.":
        "Keine Berechtigungsregel für Logitech-Empfänger installiert. install.sh ausführen, siehe README.",
    "The base station did not confirm the change.": "Die Basisstation hat die Änderung nicht bestätigt.",
    "The base station is not reachable ({error}).": "Die Basisstation ist nicht erreichbar ({error}).",
    "The headset did not confirm the change.": "Das Headset hat die Änderung nicht bestätigt.",
    "Changing settings on this headset needs \"Allow changes on untested devices\".":
        "Zum Ändern der Einstellungen dieses Headsets „Ungetestete Geräte ändern erlauben“ einschalten.",
    "The headset does not report this value. Shown is the value last set in TuxGear.":
        "Das Headset meldet diesen Wert nicht. Angezeigt wird der zuletzt in TuxGear gesetzte Wert.",
    "Light": "Licht",
    "On": "An",
    "Microphone": "Mikrofon",
    "Hear your own voice": "Eigene Stimme im Kopfhörer hören",
    "Sound": "Klang",
    "Noise filter": "Geräuschfilter",
    "Night": "Nacht",
    "Home": "Zuhause",
    "Tournament": "Turnier",
    "Lighting": "Beleuchtung",
    "Base station brightness": "Helligkeit der Basisstation",
    "Brightness": "Helligkeit",
    "Off": "Aus",
    "unknown": "unbekannt",
    "The base station does not report this value. Shown is the value last set in TuxGear.":
        "Die Basisstation meldet diesen Wert nicht. Angezeigt wird der zuletzt in TuxGear gesetzte Wert.",
    "EQ only": "Nur Equalizer",
    "The WAV file is missing or cannot be read.": "Die WAV-Datei fehlt oder kann nicht gelesen werden.",
    "The file is not a WAV file.": "Die Datei ist keine WAV-Datei.",
    "The WAV file has an unsupported format (only PCM or float).":
        "Die WAV-Datei hat ein nicht unterstütztes Format (nur PCM oder Float).",
    "The WAV file has {n} channels. A HeSuVi file has 14.": "Die WAV-Datei hat {n} Kanäle. Eine HeSuVi-Datei hat 14.",
    'This output is not running yet. Click "Set up surround", then "Restart audio".':
        'Diese Ausgabe läuft noch nicht. Auf „Raumklang einrichten“ klicken, dann „Audio neu starten“.',
    "The audio system did not answer in time.": "Das Audiosystem hat nicht rechtzeitig geantwortet.",
    "The audio system refused the change ({error}).": "Das Audiosystem hat die Änderung abgelehnt ({error}).",
    "The audio system is not reachable ({error}).": "Das Audiosystem ist nicht erreichbar ({error}).",
    "The audio system sent an answer TuxGear cannot use ({error}).":
        "Das Audiosystem hat eine Antwort geschickt, die TuxGear nicht verwenden kann ({error}).",
    "The sound settings cannot be written ({error}).": "Die Klangeinstellungen können nicht geschrieben werden ({error}).",
    "The name or file path contains characters TuxGear cannot save.":
        "Der Name oder Dateipfad enthält Zeichen, die TuxGear nicht speichern kann.",
    "Enter a name for the surround profile.": "Einen Namen für das Raumklang-Profil eingeben.",
    "Surround": "Raumklang",
    "Own values": "Eigene Werte",
    "Set up surround": "Raumklang einrichten",
    "Neutral": "Neutral",
    "Game": "Spiel",
    "Movie": "Film",
    "Music": "Musik",
    "Voice": "Stimme",
    "Bass": "Bass",
    "Preamp": "Vorverstärkung",
    "Equalizer": "Equalizer",
    "In games choose 7.1 or surround output, not headphones.":
        "Im Spiel 7.1 oder Surround als Ausgabe wählen, nicht Kopfhörer.",
    "{sign}{whole}.{tenth} dB": "{sign}{whole},{tenth} dB",
    "The name can have at most {n} characters.": "Der Name darf höchstens {n} Zeichen haben.",
    "Restart audio": "Audio neu starten",
    "Surround profiles": "Raumklang-Profile",
    "No surround profile yet. Add one with a HeSuVi WAV file (14 channels).":
        "Noch kein Raumklang-Profil. Eines mit einer HeSuVi-WAV-Datei (14 Kanäle) hinzufügen.",
    "Add profile": "Profil hinzufügen",
    "Change file": "Datei ändern",
    "Remove": "Entfernen",
    "Exceptions": "Ausnahmen",
    "Programs whose name contains one of these words keep their output when you switch the surround output.":
        "Programme, deren Name eines dieser Wörter enthält, behalten beim Umschalten des Raumklangs ihre Ausgabe.",
    "No exceptions.": "Keine Ausnahmen.",
    "Add": "Hinzufügen",
    "Restarting the audio …": "Audio wird neu gestartet …",
    "Changes take effect after restarting the audio.": "Änderungen wirken nach dem Neustart des Audios.",
    "Restart the audio now? The sound stops for a moment. Restart Discord afterwards.":
        "Audio jetzt neu starten? Der Ton setzt kurz aus. Discord danach neu starten.",
    "There is already a surround profile \"{name}\".": "Es gibt schon ein Raumklang-Profil „{name}“.",
    "The surround profile \"{name}\" was removed meanwhile. Nothing was changed.":
        "Das Raumklang-Profil „{name}“ wurde inzwischen entfernt. Es wurde nichts geändert.",
    "Choose a HeSuVi WAV file": "HeSuVi-WAV-Datei wählen",
    "WAV files (*.wav)": "WAV-Dateien (*.wav)",
    "Add exception": "Ausnahme hinzufügen",
    "Program name or part of it": "Programmname oder ein Teil davon",
    "\"{name}\" is already in the list.": "„{name}“ steht schon in der Liste.",
    "Remove surround profile": "Raumklang-Profil entfernen",
    "Remove the surround profile \"{name}\"? The WAV file stays.":
        "Raumklang-Profil „{name}“ entfernen? Die WAV-Datei bleibt erhalten.",
    "Logitech devices on Linux": "Logitech-Geräte unter Linux",
    "Version {version}": "Version {version}",
    "What TuxGear may change, when your profile loads, and the language.":
        "Was TuxGear ändern darf, wann dein Profil geladen wird und welche Sprache gilt.",
    "Language": "Sprache",
    "System language": "Systemsprache",
    "The new language shows after TuxGear restarts.": "Die neue Sprache erscheint nach einem Neustart von TuxGear.",
    "Restart TuxGear": "TuxGear neu starten",
}


_override: str | None = None


def system_language() -> str:
    """"de" for a German locale, else "en": the only two languages TuxGear shows."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if value:
            return "de" if value.split("_")[0].split(".")[0].lower() == "de" else "en"
    return "en"


def set_language(code: str | None) -> None:
    """Chosen in Settings; None follows the system language."""
    global _override
    _override = code


def language() -> str:
    return _override or system_language()


def tr(text: str, lang: str | None = None) -> str:
    if (lang or language()) != "de":
        return text
    return STRINGS.get(text, text)
