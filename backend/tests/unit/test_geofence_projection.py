"""The pure geofence-fact -> geometry mapping."""

from jbrain.analysis.geofence_projection import _geometry


def test_circle_maps_to_center_and_radius() -> None:
    value = {"center": {"latitude": 40.0, "longitude": -74.0}, "radiusMeters": 120}
    assert _geometry(value) == (40.0, -74.0, 120.0, None)


def test_polygon_maps_to_wkt_and_wins_over_a_circle() -> None:
    wkt = "POLYGON((-74 40, -74 41, -73 41, -73 40, -74 40))"
    value = {
        "center": {"latitude": 40.0, "longitude": -74.0},
        "radiusMeters": 120,
        "polygon": wkt,
    }
    assert _geometry(value) == (None, None, None, wkt)


def test_incomplete_or_nonsense_values_map_to_none() -> None:
    assert _geometry(None) is None
    assert _geometry("nope") is None
    assert _geometry({}) is None
    assert _geometry({"center": {"latitude": 40.0, "longitude": -74.0}}) is None  # no radius
    assert _geometry({"radiusMeters": 100}) is None  # no center
    assert _geometry({"center": {"latitude": 40.0}, "radiusMeters": 100}) is None  # no lon


def test_reads_the_location_screens_older_place_note() -> None:
    from jbrain.analysis.geofence_projection import place_note_fence

    body = (
        "Place geofence: Gym is a circular geofence with a radius of 75 meters centered at"
        " latitude 40.123456, longitude -74.654321."
    )
    assert place_note_fence(body) == ("Gym", 40.123456, -74.654321, 75.0)


def test_reads_the_saved_place_sentence_the_screen_and_jerv_write() -> None:
    from jbrain.analysis.geofence_projection import place_note_fence

    jerv = (
        "Gym is a saved place — a circular geofence centered at latitude 40.000000,"
        " longitude -74.000000, with a radius of 150 meters. Record it as a Place named"
        ' "Gym" with a geofence whose center is that latitude/longitude and whose'
        " radiusMeters is 150."
    )
    screen = jerv.replace(" — a", ", a")
    assert place_note_fence(jerv) == ("Gym", 40.0, -74.0, 150.0)
    assert place_note_fence(screen) == ("Gym", 40.0, -74.0, 150.0)


def test_anything_else_or_impossible_numbers_is_not_a_place_note() -> None:
    from jbrain.analysis.geofence_projection import place_note_fence

    assert place_note_fence("Met Tamsin at the gym today.") is None
    assert (
        place_note_fence(
            "Place geofence: X is a circular geofence with a radius of 75 meters centered at"
            " latitude 140.0, longitude -74.0."
        )
        is None
    )
    assert (
        place_note_fence(
            "Place geofence: X is a circular geofence with a radius of 0 meters centered at"
            " latitude 40.0, longitude -74.0."
        )
        is None
    )


def test_a_trimmed_name_still_matches_its_place() -> None:
    from jbrain.analysis.geofence_projection import _names_match

    assert _names_match("Hangar. X", "Hangar")
    assert _names_match("home", "Home")
    assert _names_match("Mom's house", "Mom s house")
    # Never a looser match: one note's fence must not land on a second place.
    assert not _names_match("Home", "Home Depot")
    assert not _names_match("Gym", "Gym Parking")
    assert not _names_match("Lab Annex", "Annex")
    assert not _names_match("Gym", "Office")
    assert not _names_match("", "Office")
