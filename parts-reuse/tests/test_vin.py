import pytest

from app import vin


def test_check_digit_known_vin():
    # Standard example VIN with a valid check digit.
    assert vin.check_digit_ok("1M8GDM9AXKP042788")


def test_normalize_rejects_bad_vin():
    with pytest.raises(vin.VinError):
        vin.normalize("1HGCM82633A00435O")  # contains O
    with pytest.raises(vin.VinError):
        vin.normalize("SHORT")


def test_offline_decode_year_and_make():
    d = vin.offline_decode("2HGFC1F79HH512044")
    assert d["make"] == "Honda"
    assert d["year"] == 2017
    assert d["source"] == "offline"


def test_parse_vpic_payload():
    payload = {"Results": [{"Make": "HONDA", "Model": "CR-V", "ModelYear": "2020", "Trim": "EX",
                            "DisplacementL": "1.5", "EngineCylinders": "4", "Turbo": "Yes"}]}
    d = vin._parse_vpic("7FARW2H52LE000000", payload)
    assert (d["make"], d["model"], d["year"]) == ("Honda", "CR-V", 2020)
    assert d["engine"] == "1.5L 4-cyl turbo"
