from app import metro


def test_find_station_english_marathi_partial():
    assert metro.find_station("District Court")["name"] == "District Court (Pink Line)"
    assert metro.find_station("हिंजवडी फेज १")["name"] == "Hinjawadi Phase 1"
    assert metro.find_station("wakad")["name"] == "Wakad Chowk"
    assert metro.find_station("nowhere") is None


def test_fare_slabs_and_full_line():
    assert metro.fare_for_km(1.5) == 12
    assert metro.fare_for_km(3) == 25
    assert metro.fare_for_km(30) == 62
    t = metro.plan_trip("Maan", "District Court")
    assert t["fare_inr"] == 62 and t["stops"] == 22 and t["direction"] == "towards District Court"
    back = metro.plan_trip("District Court", "Hinjawadi Phase 1")
    assert back["direction"] == "towards Maan" and back["path"][0].startswith("District Court")


def test_quote_needs_payment_then_issues_signed_tickets():
    q = metro.quote_ticket("s1", "District Court", "Hinjawadi Phase 1", 2)
    assert q["needs_confirmation"] and q["total_inr"] == 2 * q["fare_inr"]
    assert metro.pay_order(q["order_id"], session="other")["error"]
    paid = metro.pay_order(q["order_id"], session="s1")
    assert paid["status"] == "paid" and len(paid["tickets"]) == 2
    qr = paid["tickets"][0]["qr"]
    assert metro.verify_ticket(qr) and not metro.verify_ticket(qr[:-1] + ("0" if qr[-1] != "0" else "1"))
    assert metro.pay_order(q["order_id"], session="s1")["tickets"] == paid["tickets"]  # paying twice issues nothing new


def test_concurrent_payment_issues_one_set_of_tickets():
    from concurrent.futures import ThreadPoolExecutor
    q = metro.quote_ticket("s2", "Aundh", "Shivajinagar", 3)
    before = len(metro.TICKETS)
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda _: metro.pay_order(q["order_id"], session="s2"), range(16)))
    assert len({tuple(t["id"] for t in r["tickets"]) for r in res}) == 1 and len(metro.TICKETS) - before == 3


def test_blank_station_is_not_a_match():
    assert metro.find_station("  ") is None and "error" in metro.plan_trip(" ", "Aundh")


def test_unknown_station_is_an_error_not_a_guess():
    assert "error" in metro.plan_trip("Mars", "District Court")
