import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtGui import QColor, QFont, QPalette
    from PyQt6.QtWidgets import QApplication
    from tuxgear import theme
except ImportError:
    theme = None


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two #RRGGBB colours."""
    def luminance(hex_colour: str) -> float:
        channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@unittest.skipIf(theme is None, "PyQt6 not installed")
class ThemeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_text_colours_meet_wcag_aa_on_every_background_they_sit_on(self):
        backgrounds = (theme.SIDEBAR, theme.WINDOW, theme.SURFACE, theme.RAISED)
        for text in (theme.TEXT, theme.MUTED, theme.OK, theme.WARN, theme.ERROR):
            for background in backgrounds:
                self.assertGreaterEqual(contrast(text, background), 4.5, (text, background))
        self.assertGreaterEqual(contrast(theme.TEXT, theme.ACCENT_TINT), 4.5)  # the active nav row, tab and option
        self.assertGreaterEqual(contrast(theme.WARN, theme.ACCENT_TINT), 4.5)  # a low battery on the selected entry
        self.assertGreaterEqual(contrast(theme.TEXT, theme.BORDER), 4.5)  # a hovered button
        for background in (theme.SURFACE, theme.RAISED, theme.WINDOW):  # the focus ring and slider fill
            self.assertGreaterEqual(contrast(theme.ACCENT, background), 3.0, background)

    def test_battery_glyph_turns_to_the_warning_colour_at_20_percent_and_below(self):
        glyph = theme.BatteryGlyph()
        for percent, colour in ((100, theme.OK), (21, theme.OK), (20, theme.WARN), (3, theme.WARN)):
            glyph.setValue(percent)
            self.assertEqual(glyph.fill_colour(), QColor(colour), percent)
        glyph.setFormat("~20 %")
        self.assertEqual(glyph.text(), "~20 %")  # the shown text, approximate mark included
        self.assertEqual((glyph.minimum(), glyph.maximum()), (0, 100))
        self.assertGreater(theme.BatteryGlyph(charging=True).sizeHint().width(),
                           theme.BatteryGlyph().sizeHint().width())  # room for the charging bolt
        glyph.setFormat("100 %")
        glyph.resize(glyph.sizeHint())
        self.assertFalse(glyph.grab().isNull())  # paints without error

    def test_every_stylesheet_image_exists_and_matches_the_tokens(self):
        urls = re.findall(r'url\("([^"]+)"\)', theme.STYLESHEET)
        self.assertTrue(urls)
        for url in urls:
            self.assertTrue(Path(url).is_file(), url)
        colours = {"arrow-down.svg": theme.MUTED, "arrow-up.svg": theme.MUTED, "arrow-down-disabled.svg": theme.DISABLED,
                   "arrow-up-disabled.svg": theme.DISABLED, "check.svg": theme.WINDOW}
        for name, colour in colours.items():
            self.assertIn(f'stroke="{colour}"', (Path(theme.ASSETS) / name).read_text(), name)

    def test_illustrations_for_the_two_kinds_only(self):
        for kind in ("headset", "mouse"):
            widget = theme.illustration(kind)
            self.assertIsNotNone(widget)
            self.assertEqual((widget.width(), widget.height()), (theme.ILLUSTRATION_PX, theme.ILLUSTRATION_PX))
            self.assertTrue(widget.renderer().isValid(), kind)
        self.assertIsNone(theme.illustration("keyboard"))
        self.assertIsNone(theme.illustration(""))

    def test_apply_sets_fusion_font_palette_and_stylesheet(self):
        app = self.app
        before = (app.style().name(), app.font(), app.palette(), app.styleSheet())
        self.addCleanup(lambda: (app.setStyleSheet(before[3]), app.setPalette(before[2]), app.setFont(before[1]),
                                 QApplication.setStyle(before[0])))
        theme.apply(app)
        self.assertEqual(app.font().families()[0], theme.FONT)
        self.assertEqual(app.font().pixelSize(), theme.BODY_PX)
        self.assertEqual(app.palette().color(QPalette.ColorRole.Window), QColor(theme.WINDOW))
        self.assertEqual(app.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text),
                         QColor(theme.DISABLED))
        self.assertEqual(app.styleSheet(), theme.STYLESHEET)
        if hasattr(QFont, "Tag"):
            self.assertEqual(app.font().featureValue(QFont.Tag("tnum")), 1)
        app.setStyleSheet("")  # the style under the stylesheet
        self.assertEqual(app.style().name().lower(), "fusion")

    def test_no_shadows_gradients_or_em_dashes(self):
        for banned in ("box-shadow", "qlineargradient", "qradialgradient", "\u2014"):
            self.assertNotIn(banned, theme.STYLESHEET)


if __name__ == "__main__":
    unittest.main()
