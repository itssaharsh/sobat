from datetime import datetime

from app import metro, trains

IST = trains.IST


def at(h, m, s=0):
    return datetime(2026, 11, 20, h, m, s, tzinfo=IST)


def dep(r, towards):
    return next(d for d in r["departures"] if d["towards"] == towards)


def test_headway_boundaries():
    assert trains.headway(at(7, 29).time()) == 12
    assert trains.headway(at(7, 30).time()) == 6
    assert trains.headway(at(9, 29).time()) == 6
    assert trains.headway(at(9, 30).time()) == 12
    assert trains.headway(at(17, 0).time()) == 6 and trains.headway(at(20, 0).time()) == 12


def test_first_train_and_gap_at_terminal():
    d = dep(trains.next_trains("Maan", now=at(5, 0)), "District Court")
    assert d["time"] == "06:00" and d["then"][0] == "06:12" and not d["next_day"]


def test_peak_gap_is_six_minutes():
    d = dep(trains.next_trains("Maan", now=at(8, 0)), "District Court")
    assert d["time"] == "08:00" and d["then"][0] == "08:06"


def test_last_train_then_next_morning():
    d = dep(trains.next_trains("Maan", now=at(22, 25)), "District Court")
    assert d["next_day"] and d["time"] == "06:00"
    d = dep(trains.next_trains("Maan", now=at(22, 24)), "District Court")  # the last train itself still counts
    assert d["time"] == "22:24" and not d["next_day"]


def test_direction_and_terminus():
    assert [d["towards"] for d in trains.next_trains("Maan", now=at(8, 0))["departures"]] == ["District Court"]
    assert [d["towards"] for d in trains.next_trains("District Court", now=at(8, 0))["departures"]] == ["Maan"]
    r = trains.next_trains("Wakad Chowk", towards="Maan", now=at(8, 0))
    assert [d["towards"] for d in r["departures"]] == ["Maan"]
    assert len(trains.next_trains("Wakad Chowk", now=at(8, 0))["departures"]) == 2


def test_run_time_offset_between_stations():
    km = (metro._CUM[10] - metro._CUM[3]) * metro._SCALE
    assert abs((trains._offset(10, True) - trains._offset(3, True)) - km / trains.SPEED_KMH * 60) < 1e-9
    assert 40 < trains._offset(22, True) < 50  # about 45 min end to end
    assert abs(trains._offset(22, True) - trains._offset(0, False)) < 1e-9


def test_late_train_runs_past_midnight():
    # the 23:40 train from District Court reaches Maan side stations after midnight, still "today's" service
    d = dep(trains.next_trains("Hinjawadi Phase 1", towards="Maan", now=at(0, 5)), "Maan")
    assert d["time"] < "01:00" and not d["next_day"]


def test_unknown_station():
    assert "error" in trains.next_trains("Mars")
