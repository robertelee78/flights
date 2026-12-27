import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / 'skills' / 'flights'
spec = importlib.util.spec_from_file_location('validate_pack', ROOT / 'scripts' / 'validate_pack.py')
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)


class DisclosureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pack = Path(self.temp.name) / 'flights'
        shutil.copytree(PACK, self.pack)

    def change(self, relative, old, new):
        path = self.pack / relative
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1))

    def assert_invalid(self, expected):
        self.assertIn(expected, '\n'.join(validator.validate(self.pack)))

    def test_portable_copy(self):
        (self.pack / '.flights-install.json').write_text('{"source":"/opt/local/checkout"}')
        self.assertEqual([], validator.validate(self.pack))

    def test_missing_anchor_is_rejected(self):
        self.change('SKILL.md', 'plan/GUIDE.md#unavailable-capabilities', 'plan/GUIDE.md#missing')
        self.assert_invalid('missing anchor')

    def test_nested_registration_is_rejected(self):
        (self.pack / 'plan/SKILL.md').write_text('---\nname: plan\n---\n')
        self.assert_invalid('exactly one root SKILL.md')

    def test_unbound_leaf_is_rejected(self):
        self.change('plan/evidence/GUIDE.md', 'MUST also follow the', 'may follow the')
        self.assert_invalid('leaf must bind')

    def test_unreachable_leaf_is_rejected(self):
        self.change('SKILL.md', '[Evidence](plan/evidence/GUIDE.md)', 'Evidence')
        self.change('SKILL.md', '[evidence](plan/evidence/GUIDE.md)', 'evidence')
        self.change('SKILL.md', '[evidence diagnostics](plan/evidence/GUIDE.md#dropping-down-a-level)', 'evidence diagnostics')
        self.change('plan/GUIDE.md', '[Evidence](evidence/GUIDE.md)', 'Evidence')
        self.change('plan/GUIDE.md', '[evidence inspection](evidence/GUIDE.md)', 'evidence inspection')
        self.change('plan/intake/GUIDE.md', '[evidence inspection](../evidence/GUIDE.md)', 'evidence inspection')
        self.assert_invalid('guide unreachable')

    def test_missing_route_lead_in_is_rejected(self):
        self.change('plan/GUIDE.md', 'A session MUST open the destination', 'A session may open the destination')
        self.assert_invalid('MUST lead-in')

    def test_circular_route_is_rejected(self):
        self.change('plan/GUIDE.md', '[Evidence](evidence/GUIDE.md)', '[Root](../SKILL.md)')
        self.assert_invalid('circular route')

    def test_portability_and_missing_sections_are_rejected(self):
        self.change('plan/intake/GUIDE.md', '## Dropping down a level', '## Diagnostics')
        self.change('plan/GUIDE.md', '# Planning', '# Planning\n/Users/example/private')
        self.assert_invalid('leaf missing Dropping down a level')
        self.assert_invalid('machine-specific absolute path')

    def test_adapter_must_name_skill(self):
        (self.pack / 'agents').mkdir()
        (self.pack / 'agents' / 'adapter.yaml').write_text('description: flights\ndefault_prompt: use $trains\n')
        self.assert_invalid('adapter does not invoke flights')


if __name__ == '__main__':
    unittest.main()
