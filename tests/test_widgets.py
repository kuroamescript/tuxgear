import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication, QButtonGroup, QWidget
    from tuxgear import widgets
except ImportError:
    widgets = None


@unittest.skipIf(widgets is None, "PyQt6 not installed")
class OptionRowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def build(self, texts, per_row, tail=0, width=600):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        group = QButtonGroup(window)
        buttons = [widgets.option_button(t, f"Level {t}") for t in texts]
        for i, b in enumerate(buttons):
            group.addButton(b, i)
        row = widgets.OptionRow(buttons, per_row, tail)
        row.setParent(window)
        window.show()
        row.resize(width, row.sizeHint().height())
        self.app.processEvents()
        return row, group

    def cells(self, row):
        grid = row.layout()
        return [grid.getItemPosition(grid.indexOf(b))[:2] for b in row.buttons if not b.isHidden()]

    def test_one_row_when_it_fits_else_shorter_rows_and_back(self):
        row, _ = self.build(["Off", "1", "2", "3", "4", "5", "6"], per_row=4)
        self.assertEqual(self.cells(row), [(0, c) for c in range(7)])
        widths = {b.width() for b in row.buttons}
        self.assertLessEqual(max(widths) - min(widths), 1)  # equal columns, filling the row
        needed = sum(b.minimumWidth() for b in row.buttons[:4]) + 3 * widgets.OPTION_SPACING
        row.resize(needed, row.height())
        self.assertEqual(self.cells(row), [(0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1), (1, 2)])
        for b in row.buttons:
            self.assertGreaterEqual(b.width(), b.minimumWidth(), b.text())  # never squeezed below its text
        row.resize(600, row.height())
        self.assertEqual(self.cells(row), [(0, c) for c in range(7)])
        self.assertLessEqual(row.minimumSizeHint().width(), max(b.minimumWidth() for b in row.buttons))

    def test_tail_starts_its_own_row_and_hidden_options_leave_no_gap(self):
        row, _ = self.build(["P1", "P2", "P3", "P4", "T1", "T2"], per_row=3, tail=2)
        self.assertEqual(self.cells(row), [(0, c) for c in range(6)])  # one row while it fits, tail included
        widest = max(b.minimumWidth() for b in row.buttons)
        row.resize(3 * widest + 2 * widgets.OPTION_SPACING, row.height())
        self.assertEqual(self.cells(row), [(0, 0), (0, 1), (0, 2), (1, 0), (2, 0), (2, 1)])
        row.buttons[1].hide()
        row.relayout()
        self.assertEqual(self.cells(row), [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1)])
        row.buttons[1].show()
        row.resize(10, row.height())  # narrower than anything: the narrowest arrangement, the tail kept together
        self.assertEqual(self.cells(row), [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (4, 1)])
        self.assertEqual(row.minimumSizeHint().width(), 2 * widest + widgets.OPTION_SPACING)

    def test_before_the_first_resize_the_rows_of_per_row(self):
        buttons = [widgets.option_button(t, t) for t in ("A", "B", "C", "D", "E")]
        row = widgets.OptionRow(buttons, 3, tail=1)
        self.addCleanup(row.deleteLater)
        self.assertEqual(self.cells(row), [(0, 0), (0, 1), (0, 2), (1, 0), (2, 0)])

    def test_options_keep_radio_semantics_one_tab_stop_and_arrow_keys(self):
        row, group = self.build(["Off", "Night", "Home"], per_row=2)
        self.assertTrue(group.exclusive())
        for b in row.buttons:
            self.assertTrue(b.isCheckable())
            self.assertTrue(b.accessibleName().startswith("Level "))
            self.assertEqual(b.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        row.buttons[0].click()
        row.buttons[0].setFocus()
        self.assertEqual([b.isChecked() for b in row.buttons], [True, False, False])
        # once one option has focus the others leave the Tab chain: the row is one stop, as a radio group
        self.assertEqual([bool(b.focusPolicy() & Qt.FocusPolicy.TabFocus) for b in row.buttons], [True, False, False])
        QTest.keyClick(row.buttons[0], Qt.Key.Key_Right)  # an arrow moves to the next option and picks it
        self.assertTrue(row.buttons[1].hasFocus())
        self.assertEqual(group.checkedId(), 1)
        QTest.keyClick(row.buttons[1], Qt.Key.Key_Left)
        self.assertEqual(group.checkedId(), 0)


if __name__ == "__main__":
    unittest.main()
