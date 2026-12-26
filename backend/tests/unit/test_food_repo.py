"""Which insert failures the tracker treats as a racing twin's row (and answers with it)
and which it lets raise."""

from sqlalchemy.exc import IntegrityError

from jbrain.food.repo import _is_duplicate


class _PgError(Exception):
    def __init__(self, sqlstate: str, message: str) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


def _error(sqlstate: str, message: str) -> IntegrityError:
    return IntegrityError("INSERT", {}, _PgError(sqlstate, message))


def test_only_the_named_unique_violation_counts_as_a_twin() -> None:
    key = "food_meals_source_note_id_key"
    assert _is_duplicate(_error("23505", f'violates unique constraint "{key}"'), key)
    # The same column's foreign key failing is a real error, not a race.
    fk = 'violates foreign key constraint "food_meals_source_note_id_fkey"'
    assert not _is_duplicate(_error("23503", fk), key)
    assert not _is_duplicate(_error("23505", 'unique constraint "food_meals_pkey"'), key)
