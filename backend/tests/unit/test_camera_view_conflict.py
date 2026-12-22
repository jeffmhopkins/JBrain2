from sqlalchemy.exc import IntegrityError

from jbrain.cameras.views import _conflict


def _err(detail: str) -> IntegrityError:
    return IntegrityError("INSERT", {}, Exception(detail))


def test_duplicate_name_names_the_view() -> None:
    msg = str(_conflict(_err('violates "camera_views_name_idx"'), "Gate"))
    assert "already has a view called 'Gate'" in msg


def test_watch_race_is_not_reported_as_a_duplicate_name() -> None:
    msg = str(_conflict(_err('violates "camera_views_watch_idx"'), "Gate"))
    assert "watch view" in msg
    assert "already has a view" not in msg
