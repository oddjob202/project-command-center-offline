"""Appearance settings use a disposable database and the blank app manifest."""

import json
import sqlite3
import unittest

import appearance
import command_center
import library_files


class AppearanceTests(unittest.TestCase):
    daylight = dict(mode="real", city="brownsville", minutes=720, duration=90,
                    anchor=1797257952000, motion=True)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE workspace_settings (key TEXT PRIMARY KEY, value TEXT)")

    def test_legacy_selection_and_color_reset(self):
        self.assertEqual(appearance.current(self.db), appearance.DEFAULT)
        old = {"palette": "redrock", "artwork": "none", "accent": "#fAcE09"}
        self.db.execute("INSERT INTO workspace_settings VALUES ('appearance', ?)", (json.dumps(old),))
        self.assertEqual(appearance.current(self.db), dict(old, backdrop=None))
        appearance.save(self.db, dict(old, backdrop="#FA1234"))
        self.assertEqual(appearance.save(self.db, old), dict(old, backdrop=None))
        self.assertIsNone(appearance.current(self.db)["backdrop"])

    def test_scenes_and_custom_colors_round_trip(self):
        for artwork in appearance.ARTWORK:
            for backdrop in (None, "#000000", "#FFFFFF", "#b34Fe0"):
                with self.subTest(artwork=artwork, backdrop=backdrop):
                    selection = dict(appearance.DEFAULT, artwork=artwork, accent="#36aBee", backdrop=backdrop)
                    self.assertEqual(appearance.save(self.db, selection), selection)
                    self.assertEqual(appearance.current(self.db), selection)

    def test_saturation_round_trip_and_legacy_reset(self):
        base = dict(appearance.DEFAULT, palette="rose", daylight=self.daylight)
        for selection in (dict(base, backdropSaturation=0), dict(base, accentSaturation=200),
                          dict(base, backdropSaturation=200, accentSaturation=0),
                          dict(base, backdropSaturation=100, accentSaturation=100),
                          dict(base, backdrop="#150b0e", accent="#ea4557",
                               backdropSaturation=37, accentSaturation=148), base):
            with self.subTest(selection=selection):
                result = command_center.Handler.write_route(None, self.db, "/api/appearance", json.dumps(selection))
                self.assertEqual(result, selection)
                self.assertEqual(appearance.current(self.db), selection)

    def test_brightness_preserves_colors_and_legacy_settings(self):
        base = dict(appearance.DEFAULT, palette="rose", artwork="lantern-bend", daylight=self.daylight,
                    backdrop="#100507", accent="#eb535f", backdropSaturation=145, accentSaturation=75)
        for level in (0, 47, 100, 200):
            with self.subTest(level=level):
                selection = dict(base, backdropBrightness=level)
                result = command_center.Handler.write_route(None, self.db, "/api/appearance", json.dumps(selection))
                self.assertEqual(result, selection)
                self.assertEqual(appearance.current(self.db), selection)
        appearance.save(self.db, base)
        self.assertEqual(appearance.current(self.db), base)

    def test_invalid_color_percentages_reject_entire_update(self):
        saved = appearance.save(self.db, dict(appearance.DEFAULT, daylight=self.daylight,
                                              backdropSaturation=76, accentSaturation=123, backdropBrightness=40))
        for key in ("backdropSaturation", "accentSaturation", "backdropBrightness"):
            for bad in (-1, 201, True, False, 1.5, 100.0, "100", None, [], {}):
                with self.subTest(key=key, bad=bad):
                    payload = json.dumps(dict(saved, palette="rose", **{key: bad}))
                    with self.assertRaises(command_center.RequestError) as rejected:
                        command_center.Handler.write_route(None, self.db, "/api/appearance", payload)
                    self.assertEqual(rejected.exception.status, 400)
                    self.assertEqual(appearance.current(self.db), saved)

    def change_favorites(self, **payload):
        return command_center.Handler.write_route(None, self.db, "/api/appearance/favorites",
                                                  json.dumps(payload))["favorites"]

    def test_favorites_are_independent_newest_first_snapshots(self):
        active = appearance.save(self.db, dict(appearance.DEFAULT, artwork="jade-falls"))
        cherry = dict(appearance.DEFAULT, palette="rose", artwork="lantern-bend", daylight=self.daylight,
                      accent="#ff0011", backdrop="#160201", accentSaturation=152,
                      backdropSaturation=120, backdropBrightness=25)
        self.assertEqual(appearance.favorites(self.db), [])
        first, = self.change_favorites(action="add", name="  Black Cherry  ", selection=cherry)
        self.assertEqual(first, dict(id=first["id"], name="Black Cherry", selection=cherry))
        second, older = self.change_favorites(action="add", name="A" * 48, selection=active)
        self.assertEqual(older, first)
        self.assertNotEqual(first["id"], second["id"])
        self.db.commit()
        self.assertEqual(appearance.favorites(self.db), [second, first])
        self.assertEqual(appearance.current(self.db), active)
        self.assertEqual(self.change_favorites(action="remove", id=second["id"]), [first])
        self.assertEqual(appearance.current(self.db), active)
        appearance.save(self.db, cherry)
        self.assertEqual(self.change_favorites(action="remove", id=first["id"]), [])
        self.assertEqual(appearance.current(self.db), cherry)

    def test_favorites_reject_duplicate_names_and_equivalent_settings(self):
        base = dict(palette="rose", artwork="woodland", accent="#E83c4e")
        saved = self.change_favorites(action="add", name="Crimson", selection=base)
        with self.assertRaisesRegex(command_center.RequestError, "name"):
            self.change_favorites(action="add", name=" CRIMSON ", selection=appearance.DEFAULT)
        equivalent = dict(base, accent="#e83C4E", backdrop=None, backdropBrightness=100,
                          accentSaturation=100, backdropSaturation=100)
        with self.assertRaisesRegex(command_center.RequestError, "Crimson"):
            self.change_favorites(action="add", name="Copy", selection=equivalent)
        self.assertEqual(appearance.favorites(self.db), saved)
        self.assertEqual(len(self.change_favorites(action="add", name="Darker",
                                                  selection=dict(base, backdropBrightness=0))), 2)

    def test_bad_favorite_requests_preserve_favorites_and_current_appearance(self):
        active = appearance.save(self.db, dict(appearance.DEFAULT, palette="rose"))
        saved = self.change_favorites(action="add", name="Cherry", selection=active)
        add = dict(action="add", name="Forest", selection=appearance.DEFAULT)
        bad = [{}, dict(action="clear"), dict(action="remove", id="appearance"),
               dict(action="remove", id="0" * 32), dict(action="remove", id=None),
               dict(action="remove", id=saved[0]["id"], extra=True), dict(add, selection=None),
               dict(add, selection=dict(active, backdropBrightness=201))]
        bad.extend(dict(add, name=name) for name in (None, 4, "", "  ", "a\nb", "x" * 49))
        for payload in bad:
            with self.subTest(payload=payload), self.assertRaises(command_center.RequestError) as failure:
                self.change_favorites(**payload)
            self.assertEqual(failure.exception.status, 400)
        self.assertEqual(appearance.favorites(self.db), saved)
        self.assertEqual(appearance.current(self.db), active)

    def test_damaged_favorite_does_not_hide_other_favorites(self):
        saved = self.change_favorites(action="add", name="Forest", selection=appearance.DEFAULT)
        self.db.execute("INSERT INTO workspace_settings VALUES (?,?)", (appearance.FAVORITE_PREFIX + "0" * 32, "{"))
        self.assertEqual(appearance.favorites(self.db), saved)

    def test_invalid_updates_preserve_selection(self):
        saved = appearance.save(self.db, dict(appearance.DEFAULT, artwork="jade-falls", backdrop="#001234"))
        bad_colors = ("", "red", "#abc", "123456", "#12345678", "#GGGGGG", "#012345\n", True, 0, [], {})
        for key, values in (("artwork", ("unknown", "starfall.jpg", None, [])),
                            ("accent", bad_colors), ("backdrop", bad_colors)):
            for bad in values:
                with self.subTest(key=key, value=bad):
                    with self.assertRaises(ValueError):
                        appearance.save(self.db, dict(saved, **{key: bad}))
                    self.assertEqual(appearance.current(self.db), saved)

    def test_daylight_modes_round_trip_and_reset(self):
        base = dict(appearance.DEFAULT, artwork="cloud-harbor", backdrop="#012345", accent="#eeffAA")
        for settings in (self.daylight, dict(self.daylight, mode="original"),
                         dict(self.daylight, mode="manual", minutes=0, duration=15, anchor=0, motion=False),
                         dict(self.daylight, mode="cycle", city="new-york", minutes=1439, duration=86400,
                              anchor=4102444800000)):
            selection = dict(base, daylight=settings)
            result = command_center.Handler.write_route(None, self.db, "/api/appearance", json.dumps(selection))
            self.assertEqual(result, selection)
            self.assertEqual(appearance.current(self.db), selection)
        for reset in (base, dict(base, daylight=None)):
            appearance.save(self.db, dict(base, daylight=self.daylight))
            self.assertEqual(appearance.save(self.db, reset), base)
            self.assertEqual(appearance.current(self.db), base)

    def test_invalid_daylight_does_not_overwrite_previous_settings(self):
        saved = appearance.save(self.db, dict(appearance.DEFAULT, daylight=self.daylight))
        bad = [False, "real", [], {}, dict(self.daylight, extra=True)]
        for name in self.daylight:
            incomplete = self.daylight.copy()
            incomplete.pop(name)
            bad.append(incomplete)
        for field, values in (
                ("mode", ("", "day", [], 1)),
                ("city", ("", "../home", "Brownsville", "a" * 41, "1city", "x\n", None, {})),
                ("minutes", (False, -1, 1440, 720.0, None)),
                ("duration", (14, 86401, "90", 30.5)),
                ("anchor", (True, -1, 4102444800001, "1")),
                ("motion", (None, "false", 0, 1))):
            bad.extend(dict(self.daylight, **{field: value}) for value in values)
        for daylight in bad:
            with self.subTest(daylight=daylight):
                payload = json.dumps(dict(saved, artwork="starfall", daylight=daylight))
                with self.assertRaises(command_center.RequestError) as rejected:
                    command_center.Handler.write_route(None, self.db, "/api/appearance", payload)
                self.assertEqual(rejected.exception.status, 400)
                self.assertEqual(appearance.current(self.db), saved)

    def test_every_scene_is_served_and_packaged(self):
        additions = {"aurora-fjord", "cloud-harbor", "ember-coast", "jade-falls", "starfall", "lantern-bend"}
        self.assertEqual(appearance.ARTWORK, additions | {"woodland", "redrock", "none"})
        expected = {"moonlit-woodland.jpg", "redrock-dusk.jpg"} | {f"{name}.jpg" for name in additions}
        self.assertEqual(set(appearance.ARTWORK_FILES.values()), expected)
        for name in expected:
            self.assertEqual(command_center.STATIC["/" + name], (name, "image/jpeg"))
            self.assertEqual(library_files.FILES.count("static/" + name), 1)
