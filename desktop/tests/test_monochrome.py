import ast
import json
from pathlib import Path
import re
import unittest

DESKTOP = Path(__file__).resolve().parents[1]


class MonochromeTest(unittest.TestCase):
    def test_application_palette_has_no_colored_hex_literals(self):
        gui = (DESKTOP / 'obhod_gui.py').read_text(encoding='utf-8')
        colors = [value.value for value in ast.walk(ast.parse(gui))
                  if isinstance(value, ast.Constant) and isinstance(value.value, str)
                  and re.fullmatch(r'#[0-9a-fA-F]{6}', value.value)]
        self.assertTrue(colors)
        self.assertEqual([c for c in colors if len({c[1:3], c[3:5], c[5:7]}) != 1], [])

    def test_widget_theme_has_no_colored_hex_values(self):
        theme = json.loads((DESKTOP / 'obhod-theme.json').read_text(encoding='utf-8'))
        colors = re.findall(r'#[0-9a-fA-F]{6}', json.dumps(theme))
        self.assertIn('CTkButton', theme)
        self.assertTrue(colors)
        self.assertEqual([c for c in colors if len({c[1:3], c[3:5], c[5:7]}) != 1], [])
