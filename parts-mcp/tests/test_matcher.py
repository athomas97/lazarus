"""Direct unit tests of the pure matcher functions (no MCP layer)."""

import pytest

from parts import matcher


def test_s102_ranking():
    cmp = matcher.compare_recovery_options("S102")
    assert [o.option_id for o in cmp.options] == ["OPT-C001", "OPT-C002"]
    best = cmp.options[0]
    assert cmp.best_option_id == best.option_id
    assert best.donor_vehicle_id == "V008"
    assert (best.days_saved, best.cost_savings) == (7, 630)
    assert cmp.options[1].location.city == "Edmonton"
    assert (cmp.options[1].days_saved, cmp.options[1].cost_savings) == (5, 60)
    assert cmp.summary == "Donor vehicle V008 in Calgary can supply P205 in 2 days instead of 9, saving $630."
    assert cmp.current.source == "Ricambi Torino OEM (IT)"


def test_s103_supplier_best():
    cmp = matcher.compare_recovery_options("S103")
    best = next(o for o in cmp.options if o.option_id == cmp.best_option_id)
    assert best.source_type == "supplier_new"
    assert best.donor_vehicle_id is None
    assert "costing $25 more" in cmp.summary


def test_s104_keep_current():
    cmp = matcher.compare_recovery_options("S104")
    assert cmp.best_option_id is None
    assert cmp.options == []  # on-hold donor excluded, slower+pricier supplier dropped
    assert cmp.summary == matcher.NO_FASTER_OPTION_SUMMARY


def test_donor_must_list_part_as_harvestable():
    # C009 says V010 fits P518, but V010 no longer lists P518 as harvestable.
    ids = [o.option_id for o in matcher.find_compatible_parts("P518")]
    assert "OPT-C009" not in ids
    assert ids == ["OPT-C008"]
    # V010 is still offered for a part it does list.
    assert [o.donor_vehicle_id for o in matcher.find_compatible_parts("P519")] == ["V010"]


def test_exclude_donors_flag():
    opts = matcher.find_compatible_parts("P205", include_donor_vehicles=False)
    assert [o.source_type for o in opts] == ["supplier_aftermarket"]


def test_no_records_means_no_options():
    # P115 exists but has no compatibility record: nothing may be inferred.
    assert matcher.find_compatible_parts("P115") == []


def test_unknown_ids():
    with pytest.raises(matcher.UnknownIdError, match="Unknown service_id 'S999'"):
        matcher.get_parts_order("S999")
    with pytest.raises(matcher.UnknownIdError, match="Unknown part_number 'P999'"):
        matcher.find_compatible_parts("P999")
    with pytest.raises(matcher.UnknownIdError, match="Unknown vehicle_id 'V999'"):
        matcher.get_donor_vehicle("V999")


def test_delayed_orders_sorted_and_filtered():
    orders = matcher.list_delayed_orders()
    ids = [o.service_id for o in orders]
    assert "S105" not in ids
    assert ids[0] == "S102"
    waits = [o.days_waiting for o in orders]
    assert waits == sorted(waits, reverse=True)
    assert "S105" in [o.service_id for o in matcher.list_delayed_orders(min_days_waiting=0)]
