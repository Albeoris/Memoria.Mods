import unittest

from convert_ffrtt import decode, flatten


class FfrttConversionTests(unittest.TestCase):
    def row(self, target, **metadata):
        return {"Target": target, "Source Text SHA256": "0" * 64, **metadata}

    def test_only_differing_edition_values_are_emitted(self):
        key = "$en_fixture_1"
        row = self.row("base", **{"Edition Targets": {"Classic:en": "", "Remastered:en": "base"}})
        payload, targets, counts = flatten("fixture.json", {key: row})
        self.assertEqual(payload, {key: "base", key + ":classic": ""})
        self.assertEqual(targets[key], ["base", "", "base"])
        self.assertEqual(counts["redundant"], 1)

    def test_preserves_classic_choice_prefix_applied_by_schema_two(self):
        path = "Localization/Fields/bgbook_1.json"
        key = "$en_bgbook_1_0070"
        body = "Fixture{Line}First{Line}Second"
        base = "{X10Y10F2L3B2C3}" + body
        classic = "{X10Y10F1L2B1C2}" + body
        payload, targets, counts = flatten(path, {key: self.row(base)})
        self.assertEqual(payload, {key: base, key + ":classic": classic})
        self.assertEqual(targets[key], [base, classic, base])
        self.assertEqual(counts["projected"], 1)
        with self.assertRaisesRegex(ValueError, "expected the schema-2 Classic prefix projection"):
            flatten(path, {key: self.row("unexpected prefix")})

    def test_refuses_to_drop_choice_maps_and_unknown_row_data(self):
        key = "$en_fixture_1"
        cases = [
            ({"Choice Line Map": [0]}, "invalid choice line map"),
            ({"Unrecognized Role": "value"}, "unknown row fields"),
            ({"Edition Targets": {"Classic:fr": "value"}}, "unknown edition target"),
            ({"sourceContext": {"Unrecognized": "value"}}, "unknown source context"),
        ]
        for metadata, error in cases:
            with self.subTest(metadata=metadata), self.assertRaisesRegex(ValueError, error):
                flatten("fixture.json", {key: self.row("base", **metadata)})

    def test_refuses_duplicate_json_keys(self):
        with self.assertRaisesRegex(ValueError, "Duplicate key"):
            decode(b'{"$en_fixture_1":"base","$en_fixture_1":"other"}')
