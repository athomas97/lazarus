from app.db import make_vin


def search(client, **kw):
    r = client.post("/api/requests", json=kw)
    assert r.status_code == 201, r.text
    return r.json()


def test_cross_model_match_civic_alternator_for_crv(client):
    res = search(client, category="alternator", year=2020, make="Honda", model="CR-V", engine="1.5L 4-cyl turbo")
    assert not res["no_match"]
    best = res["matches"][0]
    assert best["group_id"] == "IC-HON-15T-ALT"
    assert best["donor"]["model"] == "Civic"
    assert best["match_type"] == "confirmed"
    assert 0.5 < best["confidence"] < 0.99
    assert best["savings"] == best["new_price"] - best["price"]


def test_engine_mismatch_is_excluded(client):
    res = search(client, category="alternator", year=2020, make="Honda", model="CR-V", engine="2.0L 4-cyl")
    assert res["no_match"]


def test_network_part_includes_transfer_cost(client):
    res = search(client, category="alternator", year=2018, make="Ford", model="F-150", engine="3.5L 6-cyl turbo")
    m = res["matches"][0]
    assert m["external"] and m["dealership_name"] == "Valley Motors"
    assert m["transfer_cost"] > 0
    only_home = search(client, category="alternator", year=2018, make="Ford", model="F-150",
                       engine="3.5L 6-cyl turbo", include_network=False)
    assert only_home["no_match"]


def test_approval_needs_full_checklist_and_reserves_part(client):
    before = client.get("/api/summary").json()["parts_reused"]  # the seed has one earlier reuse
    res = search(client, category="ac_compressor", year=2021, make="Toyota", model="Camry", engine="2.5L 4-cyl")
    m = res["matches"][0]
    sel = client.post(f"/api/requests/{res['request_id']}/select", json={"part_id": m["part_id"]}).json()
    assert sel["status"] == "pending" and sel["checklist"]

    r = client.post(f"/api/approvals/{sel['id']}/decide", json={"employee": "Sam", "decision": "approve", "checks_done": []})
    assert r.status_code == 422

    all_checks = list(range(len(sel["checklist"])))
    r = client.post(f"/api/approvals/{sel['id']}/decide",
                    json={"employee": "Sam", "decision": "approve", "checks_done": all_checks})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["part"]["status"] == "reserved"
    assert client.get("/api/summary").json()["parts_reused"] == before + 1


def test_approving_network_part_creates_purchase_request(client):
    res = search(client, category="alternator", year=2018, make="Ford", model="F-150", engine="3.5L 6-cyl turbo")
    m = res["matches"][0]
    sel = client.post(f"/api/requests/{res['request_id']}/select", json={"part_id": m["part_id"]}).json()
    r = client.post(f"/api/approvals/{sel['id']}/decide",
                    json={"employee": "Sam", "decision": "approve", "checks_done": list(range(len(sel["checklist"])))})
    trade_id = r.json()["trade_request_id"]
    assert trade_id
    incoming = client.get("/api/trade-requests", params={"dealership_id": 2}).json()["incoming"]
    assert incoming[0]["id"] == trade_id
    wrong = client.post(f"/api/trade-requests/{trade_id}/respond", json={"dealership_id": 1, "decision": "accept"})
    assert wrong.status_code == 403
    done = client.post(f"/api/trade-requests/{trade_id}/respond", json={"dealership_id": 2, "decision": "accept"}).json()
    assert done["status"] == "accepted"
    assert done["part"]["dealership_id"] == 1 and done["part"]["status"] == "reserved"


def test_no_match_drafts_italian_supplier_order(client):
    res = search(client, category="headlight_left", year=2016, make="Maserati", model="Ghibli")
    assert res["no_match"]
    italian = next(s for s in client.get("/api/suppliers").json() if s["language"] == "it")
    r = client.post(f"/api/requests/{res['request_id']}/supplier-order",
                    json={"supplier_id": italian["id"], "quantity": 1, "part_description": "Left headlight assembly"})
    assert r.status_code == 201
    order = r.json()
    assert order["drafted_by"] == "template"
    assert "Buongiorno" in order["body"] and "Hello" in order["body_english"]
    approved = client.post(f"/api/supplier-orders/{order['id']}/approve", json={"employee": "Sam"}).json()
    assert approved["status"] == "approved"


def test_register_trade_in_and_add_part(client):
    vin = make_vin("JTMW1RFV", "L", "D", "000123")  # offline: decodes Toyota 2020, model must be entered
    r = client.post("/api/vehicles", json={"vin": vin, "mileage_km": 50000})
    assert r.status_code == 422 and "model" in r.json()["detail"]
    r = client.post("/api/vehicles", json={"vin": vin, "mileage_km": 50000, "model": "RAV4", "engine": "2.5L 4-cyl"})
    assert r.status_code == 201, r.text
    veh = r.json()
    assert veh["make"] == "Toyota" and veh["year"] == 2020
    assert any(g["id"] == "IC-TOY-A25A-ALT" for g in veh["salvageable_groups"])
    p = client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": "IC-TOY-A25A-ALT", "condition": "A"})
    assert p.status_code == 201 and p.json()["price"] > 0
    bad = client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": "IC-FRD-35EB-ALT", "condition": "A"})
    assert bad.status_code == 422
    dup = client.post("/api/vehicles", json={"vin": vin, "model": "RAV4"})
    assert dup.status_code == 409


def test_marketplace_shows_only_other_dealers(client):
    parts = client.get("/api/marketplace", params={"dealership_id": 1}).json()
    assert parts and all(p["dealership_id"] != 1 for p in parts)


def test_market_value_without_key_degrades(client):
    r = client.get("/api/vehicles/1/value").json()
    assert r["market"] is None and "not configured" in r["market_error"]
    assert r["parts_value"] > 0


def test_clippy_adjustment_is_clamped(monkeypatch):
    from app import clippy

    monkeypatch.setattr(clippy, "_ask_json", lambda *a, **k: {"note": "ok", "adjustment": 0.9, "extra_checks": ["x", "y", "z"]})
    match = {"part_name": "p", "condition": "A", "donor": {}, "match_type": "confirmed",
             "confidence": 0.8, "reasons": [], "checklist": [], "notes": None}
    out = clippy.review_match(match, {})
    assert out["adjustment"] == clippy.MAX_ADJUSTMENT
    assert len(out["extra_checks"]) == 2 and out["source"] == "claude"


def test_cross_brand_bmw_part_for_toyota_supra(client):
    res = search(client, category="alternator", year=2021, make="Toyota", model="GR Supra", engine="3.0L 6-cyl turbo")
    best = res["matches"][0]
    assert best["group_id"] == "IC-BMW-B58-ALT" and best["donor"]["make"] == "BMW"
    assert not best["external"]  # the X5 is in our own stock
    assert best["savings"] > 800


def test_porsche_part_for_audi_from_network(client):
    res = search(client, category="alternator", year=2020, make="Audi", model="Q5", engine="2.0L 4-cyl turbo")
    best = res["matches"][0]
    assert best["donor"]["make"] == "Porsche" and best["dealership_name"] == "Coastal Prestige Motors"


def test_part_swap_between_dealerships(client):
    market = client.get("/api/marketplace", params={"dealership_id": 1}).json()
    theirs = next(p for p in market if p["group_id"] == "IC-BMW-ZF8-TRANS")
    ours = next(p for p in client.get("/api/parts", params={"dealership_id": 1}).json() if p["group_id"] == "IC-BMW-G05-HLL")

    r = client.post("/api/trade-requests", json={"part_id": theirs["id"], "from_dealership_id": 1, "kind": "trade"})
    assert r.status_code == 422  # a trade must offer a part
    r = client.post("/api/trade-requests", json={"part_id": theirs["id"], "from_dealership_id": 1,
                                                 "kind": "trade", "offered_part_id": ours["id"]})
    assert r.status_code == 201
    trade = r.json()
    incoming = client.get("/api/trade-requests", params={"dealership_id": 3}).json()["incoming"]
    assert incoming[0]["id"] == trade["id"]

    done = client.post(f"/api/trade-requests/{trade['id']}/respond", json={"dealership_id": 3, "decision": "accept"}).json()
    assert done["part"]["dealership_id"] == 1 and done["offered_part"]["dealership_id"] == 3
    # Completed deal still shows in both inboxes
    assert client.get("/api/trade-requests", params={"dealership_id": 1}).json()["outgoing"][0]["status"] == "accepted"


def test_sharing_toggle_hides_part_from_network(client):
    ours = client.get("/api/parts", params={"dealership_id": 1}).json()[0]
    client.patch(f"/api/parts/{ours['id']}", json={"shared": False})
    market = client.get("/api/marketplace", params={"dealership_id": 2}).json()
    assert all(p["id"] != ours["id"] for p in market)


class _FakeResp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


def test_market_value_calls_vinaudit_once_then_caches(client, monkeypatch):
    from app import config, market

    monkeypatch.setattr(config, "MARKET_VALUES_API_KEY", "test-key")
    monkeypatch.setattr(config, "ONLINE", True)
    calls = []

    def fake_get(url, params, timeout):
        calls.append((url, params))
        return _FakeResp({"success": True, "vehicle": "2019 BMW X5 xDrive40i", "mean": 41000, "count": 80,
                          "certainty": 97, "type": "tradein",
                          "prices": {"average": 41000, "below": 37000, "above": 45000}})

    monkeypatch.setattr(market.httpx, "get", fake_get)
    before = client.get("/api/health").json()["market_values"]["calls_used"]
    x5 = next(v for v in client.get("/api/vehicles").json() if v["model"] == "X5")
    first = client.get(f"/api/vehicles/{x5['id']}/value").json()
    second = client.get(f"/api/vehicles/{x5['id']}/value").json()

    assert len(calls) == 1
    url, params = calls[0]
    assert url == "https://marketvalue.vinaudit.com/v2/marketvalue"
    assert params["key"] == "test-key" and params["country"] == "canada" and params["type"] == "tradein"
    assert params["mileage"] == 70000  # 110,000 km sent as miles, rounded
    assert first["market"]["average"] == 41000 and not first["market"]["cached"]
    assert second["market"]["cached"]
    assert client.get("/api/health").json()["market_values"]["calls_used"] == before + 1


def test_market_value_no_data_is_cached(client, monkeypatch):
    from app import config, market

    monkeypatch.setattr(config, "MARKET_VALUES_API_KEY", "test-key")
    monkeypatch.setattr(config, "ONLINE", True)
    calls = []
    monkeypatch.setattr(market.httpx, "get", lambda *a, **k: calls.append(1) or _FakeResp({"success": False, "data": "no_data"}))
    for _ in range(2):
        r = client.get("/api/vehicles/1/value").json()
        assert r["market"]["success"] is False and r["market"]["reason"] == "no_data"
    assert len(calls) == 1


def test_supplier_offers_with_sponsored_slots(client):
    res = search(client, category="headlight_left", year=2016, make="Maserati", model="Ghibli")
    assert res["no_match"]
    o = client.get(f"/api/requests/{res['request_id']}/offers").json()
    names = [x["supplier"] for x in o["offers"]]
    assert "Teilehaus München GmbH" not in names  # German-only supplier doesn't cover Maserati
    assert "Ricambi Torino S.r.l." in names
    prices = [x["price"] for x in o["offers"]]
    assert prices == sorted(prices) and o["offers"][0].get("lowest_price")
    assert 1 <= len(o["sponsored"]) <= 2 and all(s["sponsored"] for s in o["sponsored"])
    assert o["sponsored"][0]["supplier"] == "PrimeLux Parts"  # highest bid that targets Maserati
    assert {s["supplier_id"] for s in o["sponsored"]} <= set(x["supplier_id"] for x in o["offers"])


def test_sponsored_click_is_charged_once_and_validated(client):
    res = search(client, category="headlight_left", year=2016, make="Maserati", model="Ghibli")
    o = client.get(f"/api/requests/{res['request_id']}/offers").json()
    ad = o["sponsored"][0]
    order = client.post(f"/api/requests/{res['request_id']}/supplier-order",
                        json={"supplier_id": ad["supplier_id"], "campaign_id": ad["campaign_id"]}).json()
    assert order["campaign_id"] == ad["campaign_id"] and order["quoted_price"] == ad["price"]
    # Claiming another supplier's campaign doesn't charge anyone
    other = client.post(f"/api/requests/{res['request_id']}/supplier-order",
                        json={"supplier_id": 2, "campaign_id": ad["campaign_id"]}).json()
    assert other["campaign_id"] is None
    rep = client.get("/api/ads/report").json()
    assert rep["revenue"] == 2.5
    camp = next(c for c in rep["campaigns"] if c["id"] == ad["campaign_id"])
    assert camp["clicks"] == 1 and camp["impressions"] >= 1


def test_demo_reset_and_scenario(client):
    scen = client.get("/api/demo/scenario").json()
    glc = scen[0]
    r = client.post("/api/vehicles", json={"vin": glc["vin"], "mileage_km": 120000})
    assert r.status_code == 201 and r.json()["model"] == "GLC"  # decodes offline from the cache
    client.post("/api/demo/reset")
    assert all(v["vin"] != glc["vin"] for v in client.get("/api/vehicles").json())


def test_vehicle_image_cached_and_budgeted(client, monkeypatch):
    import base64
    from app import config, images

    monkeypatch.setattr(config, "VEHICLE_IMAGES_API_KEY", "test-key")
    monkeypatch.setattr(config, "ONLINE", True)
    png = b"\x89PNG\r\n\x1a\nfake"
    calls = []

    def fake_get(url, params, timeout):
        calls.append(params)
        return _FakeResp({"success": True, "images": [{"content_type": "image/png", "data": base64.b64encode(png).decode()}]})

    monkeypatch.setattr(images.httpx, "get", fake_get)
    # Pick a vehicle whose image is not already cached in data/snapshot.json
    vin = next(v for v in client.get("/api/vehicles").json() if v["model"] == "X5")["vin"]
    for _ in range(2):
        r = client.get(f"/api/images/{vin}")
        assert r.status_code == 200 and r.content == png and r.headers["content-type"] == "image/png"
    assert len(calls) == 1
    assert calls[0]["key"] == "test-key" and calls[0]["format"] == "json" and calls[0]["vin"] == vin


def test_vehicle_image_errors_fall_back(client, monkeypatch):
    from app import config, images

    assert client.get("/api/images/1HGCM82633A004352").status_code == 404  # not configured
    monkeypatch.setattr(config, "VEHICLE_IMAGES_API_KEY", "test-key")
    monkeypatch.setattr(config, "ONLINE", True)
    used_before = client.get("/api/health").json()["vehicle_images"]["calls_used"]
    calls = []
    monkeypatch.setattr(images.httpx, "get", lambda *a, **k: calls.append(1) or _FakeResp({"success": False, "error": "rate_limit_exceeded"}))
    assert client.get("/api/images/1HGCM82633A004352").status_code == 404
    assert client.get("/api/images/1HGCM82633A004352").status_code == 404
    assert len(calls) == 2  # transient errors are retried, not cached
    monkeypatch.setattr(images.httpx, "get", lambda *a, **k: calls.append(1) or _FakeResp({"success": False, "error": "invalid_input"}))
    client.get("/api/images/1HGCM82633A004352")
    client.get("/api/images/1HGCM82633A004352")
    assert len(calls) == 3  # permanent "no image" answers are cached
    monkeypatch.setattr(config, "VEHICLE_IMAGES_BUDGET", used_before + 3)
    assert client.get("/api/images/2HGFC1F79HH512044").status_code == 404
    assert len(calls) == 3  # budget reached, no more calls


def test_car_outside_fitment_table_can_be_taken_in_and_matched(client):
    # 2014 Toyota Corolla: not in the interchange table, decoded from the seeded cache.
    r = client.post("/api/vehicles", json={"vin": "2T1BURHE3EC020936", "mileage_km": 160000, "dealership_id": 1})
    assert r.status_code == 201, r.text
    veh = r.json()
    groups = {g["id"]: g for g in veh["salvageable_groups"]}
    assert {"GEN-headlight_left", "GEN-alternator", "GEN-seat_front_left", "GEN-wheel"} <= set(groups)
    for gid in ("GEN-headlight_left", "GEN-alternator"):
        assert client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": gid, "condition": "B"}).status_code == 201

    # Same model, 2 years newer: matches as an unlisted fit that needs a careful check.
    res = search(client, vin=make_vin("2T1BURHE", "G", "C", "552310"), category="headlight_left")
    m = res["matches"][0]
    assert m["match_type"] == "unlisted" and m["confidence"] < 0.7
    assert any("part number" in c for c in m["checklist"])
    sel = client.post(f"/api/requests/{res['request_id']}/select", json={"part_id": m["part_id"]})
    assert sel.status_code == 201

    # Another model never gets that part, and an unknown car with no parts gets supplier offers.
    assert search(client, category="headlight_left", year=2014, make="Toyota", model="Camry")["no_match"]
    other = search(client, category="seat_front_left", year=2012, make="Lada", model="Niva")
    assert other["no_match"]
    offers = client.get(f"/api/requests/{other['request_id']}/offers")
    assert offers.status_code == 200 and offers.json()["offers"]


def test_listed_car_cannot_store_generic_duplicate(client):
    vin = make_vin("2HGFC1F7", "H", "H", "777001")
    r = client.post("/api/vehicles", json={"vin": vin, "year": 2017, "make": "Honda", "model": "Civic",
                                           "engine": "1.5L 4-cyl turbo", "dealership_id": 1})
    veh = r.json()
    assert client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": "GEN-alternator", "condition": "B"}).status_code == 422
    assert client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": "GEN-seat_front_left", "condition": "B"}).status_code == 201


def _reuse_glc_water_pump(client):
    """Take in the demo GLC, save its water pump, and approve it for the demo C300."""
    veh = client.post("/api/vehicles", json={"vin": "WDC0G4JB7HF012345", "mileage_km": 120000}).json()
    pump = next(g for g in veh["salvageable_groups"] if g["category"] == "water_pump")
    client.post(f"/api/vehicles/{veh['id']}/parts", json={"group_id": pump["id"], "condition": "B"})
    res = search(client, vin="55SWF8DB6KU330912", category="water_pump")
    m = next(x for x in res["matches"] if x["donor"]["model"] == "GLC")
    sel = client.post(f"/api/requests/{res['request_id']}/select", json={"part_id": m["part_id"]}).json()
    client.post(f"/api/approvals/{sel['id']}/decide", json={"employee": "Sam", "decision": "approve",
                                                           "checks_done": list(range(len(sel["checklist"])))})
    return veh


def test_afterlife_shows_where_parts_went(client):
    veh = _reuse_glc_water_pump(client)
    r = client.get(f"/api/vehicles/{veh['id']}/afterlife").json()
    pump = r["parts"][0]
    assert pump["fate"] == "reused" and "C-Class" in pump["text"] and pump["new_life"]
    t = r["totals"]
    assert t["parts_with_new_life"] == 1 and t["money_recovered"] == pump["price"]
    assert t["kg_diverted"] == pump["weight_kg"] > 0
    assert t["market_value"] is None and t["scrap_value_estimate"] > 0  # offline: scrap estimate instead
    assert client.get("/api/vehicles/9999/afterlife").status_code == 404


def test_dashboard_port_summary_activity_afterlife(client):
    seeded = client.get("/api/dashboard/summary?dealership_id=1").json()["metrics"]
    assert seeded["parts_reused"] == 1 and seeded["partner_deals"] == 1  # Civic history in the seed
    _reuse_glc_water_pump(client)
    s = client.get("/api/dashboard/summary?dealership_id=1", headers={"Origin": "http://localhost:3000"})
    assert s.status_code == 200 and s.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")
    body = s.json()
    assert body["module"] == "parts_reuse" and body["version"] == 1 and body["dealership"]["id"] == 1
    assert body["metrics"]["parts_reused"] == 2 and body["metrics"]["savings_total"] > seeded["savings_total"]
    assert body["metrics"]["kg_diverted"] > seeded["kg_diverted"] > 0
    network = client.get("/api/dashboard/summary").json()
    assert network["dealership"] is None
    events = client.get("/api/dashboard/activity?limit=5").json()["events"]
    assert any(e["kind"] == "part_reused" for e in events) and len(events) <= 5
    cars = client.get("/api/dashboard/afterlife?dealership_id=1").json()["cars"]
    assert any(c["parts_with_new_life"] == 1 and c["detail_url"].endswith("/afterlife") for c in cars)
    assert client.get("/api/dashboard/summary?dealership_id=999").status_code == 404


def test_dashboard_lookup_for_clippy(client):
    r = client.get("/api/dashboard/lookup", params={"part": "alternator", "year": 2020, "make": "Honda",
                                                    "model": "CR-V", "engine": "1.5L 4-cyl turbo"}).json()
    assert r["query"]["category"] == "alternator" and r["matches"] and r["answer"].startswith("Yes")
    before = client.get("/api/summary").json()
    r = client.get("/api/dashboard/lookup", params={"part": "left headlight", "vin": "ZAM57RTA3G1180455"}).json()
    assert r["query"]["category"] == "headlight_left" and not r["matches"] and r["answer"].startswith("No")
    assert client.get("/api/summary").json()["requests"] == before["requests"]  # read-only
    assert client.get("/api/dashboard/lookup", params={"part": "blinker fluid", "year": 2020, "make": "Honda",
                                                       "model": "CR-V"}).status_code == 422


def test_part_photo_offline_returns_none_not_a_drawing(client):
    r = client.get("/api/part-photo?category=alternator&make=Honda&model=Civic")
    assert r.status_code == 200 and r.json()["photo"] is None
    assert client.get("/api/part-photo?category=nope").status_code == 422


def test_part_photo_ebay_then_cached(client, monkeypatch):
    from app import config, part_images

    monkeypatch.setattr(config, "ONLINE", True)
    monkeypatch.setattr(config, "EBAY_CLIENT_ID", "id")
    monkeypatch.setattr(config, "EBAY_CLIENT_SECRET", "secret")
    calls = []

    class Resp:
        def __init__(self, data, status=200):
            self._d, self.status_code = data, status

        def json(self):
            return self._d

        def raise_for_status(self):
            pass

    monkeypatch.setattr(part_images.httpx, "post", lambda *a, **k: Resp({"access_token": "t", "expires_in": 7200}))

    def fake_get(url, **kw):
        calls.append(url)
        return Resp({"itemSummaries": [{"image": {"imageUrl": "https://i.ebayimg.com/x.jpg"}, "itemWebUrl": "https://ebay.ca/i/1"}]})

    monkeypatch.setattr(part_images.httpx, "get", fake_get)
    for _ in range(2):
        photo = client.get("/api/part-photo?category=alternator&make=Honda&model=Civic").json()["photo"]
        assert photo["url"] == "https://i.ebayimg.com/x.jpg" and photo["source"] == "ebay"
    assert len(calls) == 1  # second call served from cache


def test_commons_photo_needs_open_license(monkeypatch):
    from app import part_images

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            info = lambda lic, url: {"mime": "image/jpeg", "width": 800, "url": url, "thumburl": url,  # noqa: E731
                                     "descriptionurl": url + ".page",
                                     "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": "<a>Jo</a>"}}}
            return {"query": {"pages": {"1": {"index": 1, "imageinfo": [info("All rights reserved", "https://x/1.jpg")]},
                                        "2": {"index": 2, "imageinfo": [info("CC BY-SA 4.0", "https://x/2.jpg")]}}}}

    monkeypatch.setattr(part_images.httpx, "get", lambda *a, **k: Resp())
    photo = part_images.commons_search("alternator")
    assert photo["url"] == "https://x/2.jpg" and photo["license"] == "CC BY-SA 4.0" and photo["credit"] == "Jo"


def test_standard_part_prices_scale_with_brand_tier(client):
    from app import catalog

    assert catalog.new_price("headlight_left", "Toyota") < catalog.new_price("headlight_left", "BMW") \
        < catalog.new_price("headlight_left", "Maserati")
    r = client.get("/api/part-price?category=headlight_left&make=Lexus&model=RX").json()
    assert r["tier"] == "premium" and r["new_estimate"] == catalog.new_price("headlight_left", "Lexus")
    assert r["used_market"] is None  # no eBay keys / offline


def test_employee_can_set_part_price(client):
    part = client.get("/api/parts?dealership_id=1&status=available").json()[0]
    r = client.patch(f"/api/parts/{part['id']}", json={"price": 199})
    assert r.status_code == 200 and r.json()["price"] == 199
    assert client.patch(f"/api/parts/{part['id']}", json={"price": -5}).status_code == 422


def test_ebay_used_price_check_median_and_cache(client, monkeypatch):
    from app import config, part_images, part_prices

    monkeypatch.setattr(config, "ONLINE", True)
    monkeypatch.setattr(config, "EBAY_CLIENT_ID", "id")
    monkeypatch.setattr(config, "EBAY_CLIENT_SECRET", "secret")
    monkeypatch.setattr(part_images, "ebay_token", lambda: "t")
    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"itemSummaries": [{"price": {"value": v, "currency": "CAD"}} for v in ("120", "150", "200", "x")]}

    monkeypatch.setattr(part_prices.httpx, "get", lambda *a, **k: calls.append(k) or Resp())
    for _ in range(2):
        u = client.get("/api/part-price?category=alternator&make=Honda&model=Civic").json()["used_market"]
        assert u["median"] == 150 and u["count"] == 3 and u["low"] == 120 and u["currency"] == "CAD"
    assert len(calls) == 1 and calls[0]["params"]["filter"] == "conditions:{USED}"


def test_market_mileage_sent_in_miles_by_default(monkeypatch):
    from app import config, market

    monkeypatch.setattr(config, "MARKET_VALUES_MILEAGE_UNIT", "mi")
    assert market._mileage(120000) == 75000  # 74,565 mi rounded to 5,000
    monkeypatch.setattr(config, "MARKET_VALUES_MILEAGE_UNIT", "km")
    assert market._mileage(120000) == 120000


def test_network_failure_pauses_external_calls(client, monkeypatch):
    """Wi-Fi drops: the first failed call pauses the others, so the demo falls back instantly."""
    import httpx

    from app import config, images, net

    monkeypatch.setattr(config, "ONLINE", True)
    monkeypatch.setattr(config, "VEHICLE_IMAGES_API_KEY", "k")
    calls = []

    def down(*a, **k):
        calls.append(1)
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(images.httpx, "get", down)
    assert client.get("/api/images/WDC0G4JB7HF012345").status_code == 404
    assert not net.online() and client.get("/api/health").json()["online"] is False
    assert client.get("/api/images/55SWF8DB6KU330912").status_code == 404
    assert len(calls) == 1  # second car never waited on the network
    r = client.post("/api/vehicles", json={"vin": "WDC0G4JB7HF012345"})
    assert r.status_code == 201  # VIN decode falls back to cache or offline decode


def test_vehicle_image_timeout_does_not_trip_offline_breaker(client, monkeypatch):
    """A slow ReadTimeout on Vehicle Images uses the 20s timeout and leaves net.online() True."""
    import logging
    import httpx

    from app import config, images, net

    assert logging.getLogger("httpx").level == logging.WARNING
    monkeypatch.setattr(config, "ONLINE", True)
    monkeypatch.setattr(config, "VEHICLE_IMAGES_API_KEY", "k")
    seen_timeout = []

    def slow(*a, **k):
        seen_timeout.append(k.get("timeout"))
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(images.httpx, "get", slow)
    assert client.get("/api/images/WDC0G4JB7HF012345").status_code == 404
    assert seen_timeout == [config.VEHICLE_IMAGES_TIMEOUT]
    assert config.VEHICLE_IMAGES_TIMEOUT >= 20
    assert net.online() and client.get("/api/health").json()["online"] is True


def test_dashboard_ask_plain_question(client):
    r = client.get("/api/dashboard/ask", params={"q": "do we have an alternator for a 2020 Honda CR-V?"}).json()
    assert r["query"]["car"] == "2020 Honda CR-V" and r["answer"].startswith("Yes") and r["matches"]
    r = client.get("/api/dashboard/ask", params={"q": "any transmission for 2020 bmw x3"}).json()
    assert r["matches"] and "Coastal Prestige Motors" in r["answer"]
    r = client.get("/api/dashboard/ask", params={"q": "water pump for 55SWF8DB6KU330912"}).json()
    assert r["query"]["car"] == "2019 Mercedes-Benz C-Class"
    assert client.get("/api/dashboard/ask", params={"q": "need an alternator"}).json()["answer"].startswith("Which car?")
    assert client.get("/api/dashboard/ask", params={"q": "2020 Honda CR-V"}).json()["answer"].startswith("Which part?")


def test_seeded_civic_has_an_afterlife(client):
    civic = next(v for v in client.get("/api/vehicles").json() if v["model"] == "Civic" and v["year"] == 2017)
    r = client.get(f"/api/vehicles/{civic['id']}/afterlife").json()
    fates = {p["name"]: p["fate"] for p in r["parts"]}
    assert "reused" in fates.values() and "sold" in fates.values()
    assert r["totals"]["kg_diverted"] > 0 and r["totals"]["money_recovered"] > 0


def test_database_url_resolves_relative_to_repo_root(monkeypatch, tmp_path):
    from pathlib import Path
    from app import config

    monkeypatch.chdir(tmp_path)  # unrelated working directory
    resolved = Path(config.database_path("sqlite:///backend/lazarus.db"))
    assert resolved == (config.REPO_ROOT / "backend" / "lazarus.db").resolve()


def test_shared_db_coexistence_and_no_reseed_when_non_empty(tmp_path):
    import sqlite3
    from app import db as store

    shared_db = tmp_path / "lazarus.db"
    # Simulate teammates' tables already present in backend/lazarus.db
    raw = sqlite3.connect(shared_db)
    raw.execute("CREATE TABLE vehicles (id INTEGER PRIMARY KEY, vin TEXT UNIQUE)")
    raw.execute("CREATE TABLE parts (id INTEGER PRIMARY KEY, name TEXT)")
    raw.execute("INSERT INTO vehicles (vin) VALUES ('TEAMMATE000000001')")
    raw.execute("INSERT INTO parts (name) VALUES ('Teammate part')")
    raw.commit()
    raw.close()

    # First startup: creates pr_* tables and imports snapshot.json
    conn = store.connect(str(shared_db))
    store.init(conn)
    assert conn.execute("SELECT COUNT(*) FROM pr_vehicles").fetchone()[0] == 12
    assert conn.execute("SELECT COUNT(*) FROM pr_market_cache").fetchone()[0] == 1
    # Mutate a row and run init() again: must NOT drop, truncate, or reseed
    conn.execute("UPDATE pr_dealerships SET name = 'Custom Dealer' WHERE id = 1")
    conn.commit()
    store.init(conn)
    assert conn.execute("SELECT name FROM pr_dealerships WHERE id = 1").fetchone()[0] == "Custom Dealer"
    # Teammates' tables remain completely untouched
    assert conn.execute("SELECT vin FROM vehicles").fetchone()[0] == "TEAMMATE000000001"
    assert conn.execute("SELECT name FROM parts").fetchone()[0] == "Teammate part"
    conn.close()


def test_demo_reset_uses_copy_without_modifying_primary_db_or_snapshot(client):
    import sqlite3
    from app import config, db as store

    primary_path = config.database_path()
    snapshot_before = config.SNAPSHOT_PATH.read_bytes()

    scen = client.get("/api/demo/scenario").json()
    glc = scen[0]
    assert client.post("/api/vehicles", json={"vin": glc["vin"], "mileage_km": 120000}).status_code == 201

    assert client.post("/api/demo/reset").status_code == 200
    assert store.active_db_path() != primary_path
    # Demo copy has a fresh snapshot (GLC is not in the copy)
    assert all(v["vin"] != glc["vin"] for v in client.get("/api/vehicles").json())
    # Primary DB still has the GLC row (never dropped or truncated)
    primary = sqlite3.connect(primary_path)
    assert primary.execute("SELECT 1 FROM pr_vehicles WHERE vin = ?", (glc["vin"],)).fetchone() is not None
    primary.close()
    # Snapshot file is untouched
    assert config.SNAPSHOT_PATH.read_bytes() == snapshot_before


def test_match_and_afterlife_include_cached_image_without_api_calls(client):
    """Cached VinAudit photos in pr_vehicle_images surface in match and afterlife responses offline with 0 API calls."""
    before = client.get("/api/health").json()["vehicle_images"]
    assert before["cached"] >= 1

    mazda = next(v for v in client.get("/api/vehicles").json() if v["model"] == "Mazda3")
    expected_url = f"/api/images/{mazda['vin']}"

    # Afterlife response includes the cached car photo URL and the endpoint serves the cached image bytes
    life = client.get(f"/api/vehicles/{mazda['id']}/afterlife").json()
    assert life["vehicle"]["image_url"] == expected_url
    img_resp = client.get(expected_url)
    assert img_resp.status_code == 200 and img_resp.headers["content-type"].startswith("image/") and len(img_resp.content) > 100

    # Match response includes donor image_url for cached donor and target image_url field (None when uncached -> SVG fallback)
    res = search(client, category="alternator", year=2018, make="Mazda", model="Mazda3", engine="2.5L 4-cyl")
    assert not res["no_match"]
    assert "image_url" in res["target"] and res["target"]["image_url"] is None
    m = next(x for x in res["matches"] if x["donor"]["vin"] == mazda["vin"])
    assert m["donor"]["image_url"] == expected_url

    # Zero live VinAudit queries spent
    after = client.get("/api/health").json()["vehicle_images"]
    assert after["calls_used"] == before["calls_used"]


def test_backend_donor_sync_giulia_match_and_safety_exclusion(client, monkeypatch):
    """Donor 2018 Giulia and its donor_vehicle parts sync idempotently from backend tables;
    for-sale cars are skipped; Maria's 2017 Giulia matches the driver window regulator vs $410 OEM;
    the safety-critical airbag never matches; DEMO* VINs skip NHTSA and VinAudit."""
    from app import config, db as store, images, market, vin as vinlib

    # Simulate backend/seeds.py tables created after initial startup.
    conn = store.connect()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS vehicles (
            id INTEGER PRIMARY KEY, vin TEXT UNIQUE, make TEXT, model TEXT, trim TEXT,
            year INTEGER, mileage_km INTEGER, inventory_status TEXT
        );
        CREATE TABLE IF NOT EXISTS parts (
            id INTEGER PRIMARY KEY, part_number TEXT, name TEXT, source TEXT,
            donor_vehicle_id INTEGER, location TEXT, condition TEXT, lead_time_days INTEGER,
            cost REAL, available INTEGER, safety_critical INTEGER,
            fits_make TEXT, fits_model TEXT, fits_year_from INTEGER, fits_year_to INTEGER
        );
    """)
    conn.executemany(
        "INSERT INTO vehicles (id, vin, make, model, trim, year, mileage_km, inventory_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (1, "DEMO0000000000002", "Ford", "F-150", "XLT", 2021, 52000, "for_sale"),
            (2, "DEMO0000000000006", "Alfa Romeo", "Giulia", None, 2017, 142000, "customer_owned"),
            (3, "DEMO0000000000007", "Alfa Romeo", "Giulia", None, 2018, 168000, "donor"),
        ],
    )
    conn.executemany(
        "INSERT INTO parts (part_number, name, source, donor_vehicle_id, location, condition, lead_time_days, "
        "cost, available, safety_critical, fits_make, fits_model, fits_year_from, fits_year_to) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            ("WR-GIULIA-DRV", "Driver window regulator", "donor_vehicle", 3, "Our lot", "used-good", 0, 120, 1, 0,
             "Alfa Romeo", "Giulia", 2017, 2019),
            ("WR-GIULIA-DRV", "Driver window regulator", "salvage_yard", None, "Calgary, AB", "used-good", 2, 180, 1, 0,
             "Alfa Romeo", "Giulia", 2017, 2019),
            ("WR-GIULIA-DRV", "Driver window regulator", "new_oem", None, "Italy", "new", 21, 410, 1, 0,
             "Alfa Romeo", "Giulia", 2017, 2019),
            ("AIRBAG-GIULIA-DRV", "Driver airbag module", "donor_vehicle", 3, "Our lot", "used-good", 0, None, 1, 1,
             "Alfa Romeo", "Giulia", 2017, 2019),
        ],
    )
    conn.commit()
    conn.close()

    # Manual sync picks up the backend tables; running a second time is idempotent.
    first = client.post("/api/sync/backend").json()
    assert first == {"vehicles_imported": 1, "parts_imported": 2}
    second = client.post("/api/sync/backend").json()
    assert second == {"vehicles_imported": 0, "parts_imported": 0}

    # Only the donor Giulia is imported; the for-sale F-150 and customer-owned car are not.
    vins = {v["vin"] for v in client.get("/api/vehicles").json()}
    assert "DEMO0000000000007" in vins
    assert "DEMO0000000000002" not in vins
    assert "DEMO0000000000006" not in vins

    # DEMO* VINs never call NHTSA or VinAudit even when online with keys set.
    monkeypatch.setattr(config, "ONLINE", True)
    monkeypatch.setattr(config, "VEHICLE_IMAGES_API_KEY", "k")
    monkeypatch.setattr(config, "MARKET_VALUES_API_KEY", "k")
    monkeypatch.setattr(vinlib.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("vPIC called")))
    monkeypatch.setattr(images.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Images called")))
    monkeypatch.setattr(market.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Market called")))

    assert client.get("/api/images/DEMO0000000000007").status_code == 404
    assert client.get("/api/vin/DEMO0000000000006").status_code == 200

    # Maria's 2017 Giulia matches the donor driver window regulator as a confirmed fit, saving $290 vs $410 OEM.
    reg_res = search(client, category="window_regulator", vin="DEMO0000000000006",
                     year=2017, make="Alfa Romeo", model="Giulia")
    assert len(reg_res["matches"]) == 1
    m = reg_res["matches"][0]
    assert m["part_number"] == "WR-GIULIA-DRV"
    assert m["match_type"] == "confirmed"
    assert m["price"] == 120.0
    assert m["new_price"] == 410.0
    assert m["savings"] == 290.0

    # The safety-critical airbag never matches, and is labeled "not reusable, safety part" in parts list.
    airbag_res = search(client, category="airbag", vin="DEMO0000000000006",
                        year=2017, make="Alfa Romeo", model="Giulia")
    assert airbag_res["matches"] == []
    parts = client.get("/api/parts").json()
    airbag = next(p for p in parts if p.get("part_number") == "AIRBAG-GIULIA-DRV")
    assert airbag["safety_critical"] is True
    assert airbag["safety_note"] == "not reusable, safety part"
