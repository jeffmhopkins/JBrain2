"""The food tables' parser (FOOD_TRACKER_PLAN.md F7a): what a row of each download becomes, and
what is dropped as an entry error rather than shown to the model as a reference."""

import gzip
import io
import zipfile
from pathlib import Path

import pytest

from jbrain.food import refs_parse as rp


def test_copy_text_escapes_what_would_split_a_row() -> None:
    assert rp.line(("a\tb", "c\nd", "e\\f", None, 1.5)) == "a\\tb\tc\\nd\te\\\\f\t\\N\t1.5\n"
    assert rp.field("nul\x00byte") == "nulbyte"


def _off(**over: str) -> dict[str, str]:
    row = {
        "code": "3017620422003",
        "product_name": "Nutella",
        "generic_name": "",
        "brands": "Ferrero,Nutella",
        "serving_size": "15 g",
        "energy-kcal_100g": "539",
        "energy_100g": "",
        "proteins_100g": "6.3",
        "carbohydrates_100g": "57.5",
        "fat_100g": "30.9",
    }
    return row | over


def test_off_row_keeps_a_good_product() -> None:
    assert rp.off_row(_off()) == (
        "3017620422003",
        "Nutella",
        "Ferrero",
        539.0,
        6.3,
        57.5,
        30.9,
        "serving 15 g",
    )


def test_off_row_rounds_what_a_real_cannot_hold() -> None:
    row = rp.off_row(_off(proteins_100g="6.8e-62", fat_100g="30.94449"))
    assert row is not None
    assert (row[4], row[6]) == (0.0, 30.944)


def test_off_row_converts_kilojoules_and_falls_back_to_the_generic_name() -> None:
    row = rp.off_row(
        _off(
            product_name="",
            generic_name="Hazelnut spread",
            **{"energy-kcal_100g": "", "energy_100g": "2255"},
        )
    )
    assert row is not None
    assert row[1] == "Hazelnut spread"
    assert row[3] == pytest.approx(539.0, abs=0.1)


@pytest.mark.parametrize(
    "over",
    [
        {"code": ""},
        {"code": "abc"},
        {"product_name": "", "generic_name": ""},
        {"energy-kcal_100g": "", "energy_100g": ""},
        {"energy-kcal_100g": "nan"},
        {"energy-kcal_100g": "inf"},
        {"energy-kcal_100g": "1e300"},
        {"energy-kcal_100g": "1200"},
        {"energy-kcal_100g": "-1"},
        {"proteins_100g": "-2"},
        {"proteins_100g": "60", "carbohydrates_100g": "60"},
    ],
)
def test_off_row_drops_entry_errors(over: dict[str, str]) -> None:
    assert rp.off_row(_off(**over)) is None


def test_usda_rows() -> None:
    foods = list(
        rp.usda_food(
            iter(
                [
                    {"fdc_id": "1", "data_type": "sr_legacy_food", "description": "Egg, raw"},
                    {"fdc_id": "2", "data_type": "sub_sample_food", "description": "Lab sample"},
                    {"fdc_id": "x", "data_type": "sr_legacy_food", "description": "Bad id"},
                    {"fdc_id": "3", "data_type": "sr_legacy_food", "description": " "},
                ]
            )
        )
    )
    assert foods == [(1, "sr_legacy_food", "Egg, raw")]
    nutrients = list(
        rp.usda_nutrient(
            iter(
                [
                    {"fdc_id": "1", "nutrient_id": "1008", "amount": "143"},
                    {"fdc_id": "1", "nutrient_id": "1093", "amount": "142"},
                    {"fdc_id": "1", "nutrient_id": "1003", "amount": ""},
                    {"fdc_id": "1", "nutrient_id": "1004", "amount": "-1"},
                ]
            )
        )
    )
    assert nutrients == [(1, 1008, 143.0)]
    branded = list(
        rp.usda_branded(
            iter(
                [
                    {
                        "fdc_id": "5",
                        "brand_owner": "Nestle",
                        "brand_name": "",
                        "gtin_upc": "00050000123456",
                        "serving_size": "15.0",
                        "serving_size_unit": "ML",
                        "household_serving_fulltext": "1 Tbsp",
                    },
                    {"fdc_id": "6", "gtin_upc": "n/a", "serving_size": "", "serving_size_unit": ""},
                ]
            )
        )
    )
    assert branded == [
        (5, "Nestle", "00050000123456", "serving 1 Tbsp (15 ml)"),
        (6, "", None, ""),
    ]


def test_usda_portions_read_each_releases_own_shape() -> None:
    units = {1000: "cup", 9999: "undetermined"}
    rows = [
        # FNDDS: the description says it all.
        {"fdc_id": "1", "seq_num": "1", "portion_description": "1 cup", "gram_weight": "246"},
        {"fdc_id": "1", "portion_description": "Quantity not specified", "gram_weight": "100"},
        # Foundation: an amount and a unit.
        {"fdc_id": "2", "amount": "1", "measure_unit_id": "1000", "gram_weight": "140"},
        # SR Legacy: the measure sits in the modifier, the unit undetermined.
        {
            "fdc_id": "3",
            "amount": "1",
            "measure_unit_id": "9999",
            "modifier": "large",
            "gram_weight": "50",
        },
        {"fdc_id": "4", "portion_description": "1 slice", "gram_weight": "0"},
        {"fdc_id": "5", "amount": "", "measure_unit_id": "9999", "gram_weight": "10"},
    ]
    assert list(rp.usda_portion(iter(rows), units)) == [
        (1, 1, "1 cup", 246.0),
        (2, 0, "1 cup", 140.0),
        (3, 0, "1 large", 50.0),
    ]


def test_run_streams_a_zip_member_and_a_gzip(tmp_path: Path) -> None:
    folder = "FoodData_Central_x"
    zpath = tmp_path / "usda.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr(
            f"{folder}/food.csv",
            '"fdc_id","data_type","description"\n"1","survey_fndds_food","Coffee, brewed"\n'
            '"2","survey_fndds_food","Torn"\n"3"\n',
        )
        zf.writestr(f"{folder}/measure_unit.csv", '"id","name"\n"9999","undetermined"\n')
    size = rp.usda_members(str(zpath))["food"]
    assert set(rp.usda_members(str(zpath))) == {"food"}
    out = io.StringIO()
    seen: list[tuple[int, int]] = []
    assert rp.run("usda", str(zpath), "food", out, lambda d, t: seen.append((d, t))) == 2
    assert out.getvalue() == "1\tsurvey_fndds_food\tCoffee, brewed\n2\tsurvey_fndds_food\tTorn\n"
    assert seen[-1] == (size, size)
    assert rp.run("usda", str(zpath), "portion", io.StringIO(), lambda d, t: None) == 0

    gpath = tmp_path / "off.csv.gz"
    header = "code\tproduct_name\tenergy-kcal_100g\tbrands\n"
    gpath.write_bytes(gzip.compress((header + '42424242\tA "quoted" bar\t400\tAcme\n').encode()))
    out = io.StringIO()
    assert rp.run("off", str(gpath), "", out, lambda d, t: None) == 1
    assert out.getvalue().split("\t")[1] == 'A "quoted" bar'


def test_main_writes_rows_and_progress(
    tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    gpath = tmp_path / "off.csv.gz"
    gpath.write_bytes(gzip.compress(b"code\tproduct_name\tenergy-kcal_100g\n12345678\tBar\t400\n"))
    assert rp.main(["refs_parse", "off", str(gpath)]) == 0
    captured = capsysbinary.readouterr()
    assert captured.out == b"12345678\tBar\t\t400.0\t\\N\t\\N\t\\N\t\n"
    assert captured.err.startswith(b"P ")


def test_a_runaway_line_is_skipped_and_a_huge_file_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rp, "MAX_LINE", 64)
    header = "code\tproduct_name\tenergy-kcal_100g\n"
    body = header + "11111111\t" + "x" * 500 + "\t400\n" + "22222222\tBar\t400\n"
    gpath = tmp_path / "off.csv.gz"
    gpath.write_bytes(gzip.compress(body.encode()))
    out = io.StringIO()
    assert rp.run("off", str(gpath), "", out, lambda d, t: None) == 1
    assert out.getvalue().startswith("22222222\tBar")

    monkeypatch.setattr(rp, "MAX_TEXT", 40)
    with pytest.raises(rp.TooLarge):
        rp.run("off", str(gpath), "", io.StringIO(), lambda d, t: None)


def test_too_many_rows_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rp, "MAX_ROWS", 2)
    rows = "".join(f"{10000000 + i}\tBar\t400\n" for i in range(5))
    gpath = tmp_path / "off.csv.gz"
    gpath.write_bytes(gzip.compress(("code\tproduct_name\tenergy-kcal_100g\n" + rows).encode()))
    with pytest.raises(rp.TooLarge):
        rp.run("off", str(gpath), "", io.StringIO(), lambda d, t: None)
