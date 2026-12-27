#
# svc-inventory-zoho, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Tests of the Zoho Inventory plugin against a stand-in for Zoho.

It keeps items, purchase orders and adjustments, and answers in the shapes of
Zoho's own OpenAPI description of its Inventory API. Nothing here touches the
network, and nothing here has been said by Zoho itself.
"""

import pytest

URL = "https://inventory.zoho.eu"
API = "https://www.zohoapis.eu/inventory/v1"
ACCOUNTS = "https://accounts.zoho.eu/oauth/v2/token"


def _item(id, sku, name, **more):
    return dict(
        {
            "item_id": id,
            "sku": sku,
            "name": name,
            "part_number": "",
            "status": "active",
            "can_be_purchased": True,
            "purchase_rate": 0,
            "vendor_id": "",
            "vendor_name": "",
            "locations": [],
            "actual_available_stock": 0,
        },
        **more,
    )


def _place(id, name, free, **more):
    # Zoho's description has these numbers as strings.
    return dict(
        {"location_id": id, "location_name": name, "status": "active", "location_actual_available_stock": str(free)},
        **more,
    )


class Zoho:
    """What Zoho answers, and what it keeps."""

    def __init__(self):
        self.per_page = None
        self.organizations = [
            {"organization_id": "10", "name": "Zillum", "is_default_org": True, "currency_code": "EUR"},
            {"organization_id": "20", "name": "Other", "is_default_org": False, "currency_code": "USD"},
        ]
        for organization in self.organizations:
            organization["price_precision"] = 2
        self.vendors = {
            "v1": {"contact_id": "v1", "contact_name": "McMaster-Carr", "currency_code": "EUR"},
            "v2": {"contact_id": "v2", "contact_name": "DigiKey", "currency_code": "EUR"},
            "v3": {"contact_id": "v3", "contact_name": "Mouser", "currency_code": "USD"},
        }
        self.items = [
            _item(
                "i1",
                "SCR-M3-8",
                "M3x8 screw",
                part_number="91290A113",
                purchase_rate=0.12,
                vendor_id="v1",
                vendor_name="McMaster-Carr",
                locations=[_place("l1", "Bench", 10), _place("l2", "Garage", 40), _place("l3", "Shut", 99, status="x")],
            ),
            _item(
                "i2",
                "IC-1",
                "LM358",
                part_number="LM358DR",
                manufacturer="Texas Instruments",
                purchase_rate=0.21,
                vendor_id="v2",
                vendor_name="DigiKey",
                actual_available_stock=12,
            ),
            _item("i3", "FREE-1", "A gift", actual_available_stock=5),
            _item("i4", "SN-1", "A scale", actual_available_stock=3, track_serial_number=True),
            _item("i5", "US-1", "A dollar part", purchase_rate=3, vendor_id="v3", vendor_name="Mouser"),
        ]
        self.orders, self.adjustments = [], []
        self.grants = []
        self.refuse = {}

    def __call__(self, method, url, query, body):
        if url == ACCOUNTS:
            self.grants.append(query["grant_type"])
            if query["client_secret"] != "secret":
                return 200, {"error": "invalid_client"}
            if query["grant_type"] == "authorization_code":
                if query["code"] != "the-code":
                    return 200, {"error": "invalid_code"}
                return 200, {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
            if query.get("refresh_token") != "refresh":
                return 200, {"error": "invalid_code"}
            return 200, {"access_token": "access", "expires_in": 3600, "api_domain": "https://www.zohoapis.eu"}
        assert url.startswith(API), url
        path = url[len(API) :]
        if path == "/organizations":
            return 200, {"code": 0, "message": "success", "organizations": self.organizations}
        assert query["organization_id"] in ("10", "20")
        for refused, why in self.refuse.items():
            if (method, path) == refused:
                return 400, {"code": 1, "message": why}
        kind, _, rest = path[1:].partition("/")
        return getattr(self, "%s_%s" % (method.lower(), kind))(rest, query, body)

    def listed(self, name, rows, query):
        size = self.per_page or int(query["per_page"])
        page = int(query["page"])
        more = len(rows) > page * size
        return 200, {
            "code": 0,
            name: rows[(page - 1) * size : page * size],
            "page_context": {"page": page, "per_page": size, "has_more_page": more},
        }

    def get_items(self, id, query, body):
        if not id:
            keys = ("item_id", "sku", "name", "part_number", "status")
            return self.listed("items", [{key: item[key] for key in keys} for item in self.items], query)
        return 200, {"code": 0, "item": next(item for item in self.items if item["item_id"] == id)}

    def get_contacts(self, id, query, body):
        return 200, {"code": 0, "contact": self.vendors[id]}

    def get_purchaseorders(self, id, query, body):
        return self.listed("purchaseorders", self.orders[::-1], query)

    def post_purchaseorders(self, rest, query, body):
        if rest:
            id, _, what = rest.partition("/")
            assert what == "status/issued"
            next(order for order in self.orders if order["purchaseorder_id"] == id)["status"] = "issued"
            return 200, {"code": 0, "message": "Purchase order status has been changed to 'Issued'."}
        number = len(self.orders) + 1
        order = dict(
            body,
            purchaseorder_id="p%d" % number,
            purchaseorder_number="PO-%05d" % number,
            status="draft",
            currency_code=self.vendors[body["vendor_id"]]["currency_code"],
            sub_total=sum(round(line["rate"] * line["quantity"] + 1e-9, 2) for line in body["line_items"]),
        )
        self.orders.append(order)
        return 201, {"code": 0, "purchaseorder": order}

    def get_inventoryadjustments(self, id, query, body):
        return self.listed("inventory_adjustments", self.adjustments[::-1], query)

    def post_inventoryadjustments(self, rest, query, body):
        for line in body["line_items"]:
            item = next(item for item in self.items if item["item_id"] == line["item_id"])
            if "location_id" in body:
                place = next(place for place in item["locations"] if place["location_id"] == body["location_id"])
                left = int(place["location_actual_available_stock"]) + line["quantity_adjusted"]
                place["location_actual_available_stock"] = str(left)
            else:
                item["actual_available_stock"] += line["quantity_adjusted"]
        made = dict(body, inventory_adjustment_id="a%d" % (len(self.adjustments) + 1))
        self.adjustments.append(made)
        return 201, {"code": 0, "inventory_adjustment": made}

    def delete_inventoryadjustments(self, id, query, body):
        self.adjustments = [one for one in self.adjustments if one["inventory_adjustment_id"] != id]
        return 200, {"code": 0}


@pytest.fixture
def zoho(system):
    system.handle = Zoho()
    return system.handle


CLIENT = {"url": URL, "client_id": "id", "client_secret": "secret", "refresh_token": "refresh"}
STOCK = dict(CLIENT, role="stock")
BUY = dict(CLIENT, role="purchasing")


def order(ask, parameters, quote, **more):
    dry = ask("order", parameters, cartId=quote["cartId"], dryRun=True)
    more = {"maxTotal": dry["total"], "currency": dry["currency"], **more}
    return dry, ask("order", parameters, cartId=quote["cartId"], **more)


# --- what is found ---


@pytest.mark.parametrize(
    "vendor, sku, count, available",
    [
        ("mcmaster", "91290a113", 50, True),  # its preferred vendor, by the MPN
        ("McMaster-Carr", "SCR-M3-8", 1, True),  # and by the SKU
        ("mcmaster", "91290A113", 51, False),  # not as many
        ("Texas Instruments", "LM358DR", 12, True),  # its manufacturer
        ("Analog Devices", "LM358DR", 1, False),  # not its manufacturer
        ("zoho", "FREE-1", 5, True),  # Zoho's own SKU
        ("Zoho Inventory", "a gift", 5, True),  # or name
        ("zoho", "91290A113", 1, False),  # which an MPN is not
    ],
)
def test_avail(ask, zoho, vendor, sku, count, available):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert said["available"] is available, said


@pytest.mark.usefixtures("pieces")
@pytest.mark.parametrize(
    "vendor, sku, count, there",
    [
        ("mcmaster", "91290A113", 51, 50),  # not as many
        ("mcmaster", "91290A113", 50, 50),  # enough
        ("zoho", "91290A113", 1, 0),  # not Zoho's SKU for it
        ("zoho", "SN-1", 1, 0),  # which one to take is for a person to say
    ],
)
def test_too_few_are_said_how_many_there_are(ask, zoho, cart, vendor, sku, count, there):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert (said["available"], said["pieces"]) == (count <= there, there), said
    if there:
        # And those can be had: the rest is the next supplier's.
        assert ask("quote", STOCK, cart=cart((vendor, sku, there, 1)))["price"] == 0


def test_a_location_holds_only_its_own(ask, zoho):
    here = dict(STOCK, location="garage")
    assert ask("avail", here, vendor="mcmaster", sku="91290A113", count=40)["available"]
    said = ask("avail", here, vendor="mcmaster", sku="91290A113", count=41)
    assert not said["available"] and "40 of SCR-M3-8 free in 'garage'" in said["reason"]
    with pytest.raises(RuntimeError, match="no location 'attic' for SCR-M3-8: it has Bench, Garage"):
        ask("avail", dict(STOCK, location="attic"), vendor="mcmaster", sku="91290A113", count=1)


def test_what_has_a_serial_number_is_not_taken(ask, zoho):
    said = ask("avail", STOCK, vendor="zoho", sku="SN-1", count=1)
    assert not said["available"] and "serial numbers" in said["reason"]


def test_what_is_not_said_is_not_nothing(ask, zoho):
    del zoho.items[1]["actual_available_stock"]
    with pytest.raises(RuntimeError, match="did not say how many of IC-1 are free"):
        ask("avail", STOCK, vendor="zoho", sku="IC-1", count=1)


# --- stock ---


def test_stock_is_free_until_its_cost_is_asked_for(ask, zoho, cart):
    of = cart(("mcmaster", "91290A113", 50, 100))
    said = ask("quote", STOCK, cart=of, userInfo={"currency": "EUR"})
    assert (said["price"], said["currency"]) == (0.0, "EUR")
    said = ask("quote", dict(STOCK, useCost=True), cart=of)
    assert (said["price"], said["currency"]) == (6.0, "EUR")
    # A cost nobody entered is not a cost of nothing.
    said = ask("quote", dict(STOCK, useCost=True), cart=cart(("zoho", "FREE-1", 1, 1)))
    assert said["price"] is None and "no cost for FREE-1" in said["message"]


def test_an_order_takes_it_out_of_stock_once(ask, zoho, cart):
    quote = ask("quote", STOCK, cart=cart(("mcmaster", "91290A113", 45, 100), ("zoho", "FREE-1", 2, 1)))
    dry, done = order(ask, STOCK, quote)
    assert dry["dryRun"] and "40 of SCR-M3-8 from Garage, 5 of SCR-M3-8 from Bench" in dry["message"]
    assert done["total"] == 0.0 and done["orderId"].startswith("PartCAD-")
    # Three places, three adjustments; what is left is what the next one sees.
    taken = [(one.get("location_id"), one["line_items"][0]["quantity_adjusted"]) for one in zoho.adjustments]
    assert taken == [("l2", -40), ("l1", -5), (None, -2)]
    assert ask("avail", STOCK, vendor="zoho", sku="FREE-1", count=3)["available"]
    assert not ask("avail", STOCK, vendor="zoho", sku="FREE-1", count=4)["available"]
    with pytest.raises(RuntimeError, match="ordered already"):
        ask("order", STOCK, cartId=quote["cartId"], maxTotal=0, currency="USD")
    assert len(zoho.adjustments) == 3


def test_an_order_is_known_by_what_zoho_lists_too(ask, zoho, cart, tmp_path, monkeypatch):
    quote = ask("quote", STOCK, cart=cart(("zoho", "FREE-1", 1, 1)))
    order(ask, STOCK, quote)
    zoho.per_page = 1
    for n in range(3):  # and somebody else's since
        zoho.adjustments.append(dict(zoho.adjustments[0], reference_number="other-%d" % n))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "another machine"))
    with pytest.raises(RuntimeError, match="ordered already"):
        ask("order", STOCK, cartId=quote["cartId"], maxTotal=0, currency="USD")


def test_half_an_order_is_put_back(ask, zoho, cart, system):
    quote = ask("quote", STOCK, cart=cart(("mcmaster", "91290A113", 45, 100)))
    keep = zoho.post_inventoryadjustments

    def second_refused(rest, query, body):
        if zoho.adjustments:
            return 400, {"code": 9, "message": "Stock is locked."}
        return keep(rest, query, body)

    zoho.post_inventoryadjustments = second_refused
    with pytest.raises(RuntimeError, match="Stock is locked"):
        ask("order", STOCK, cartId=quote["cartId"], maxTotal=0, currency="USD")
    assert zoho.adjustments == []
    assert [asked[0] for asked in system.wrote] == ["POST", "POST", "DELETE"]


# --- purchasing ---


def test_purchasing_is_a_draft_per_vendor(ask, zoho, cart):
    of = cart(("mcmaster", "91290A113", 150, 100), ("Texas Instruments", "LM358DR", 10, 1))
    quote = ask("quote", BUY, cart=of)
    # Zoho prices single parts, and the vendor sells whole packs of them: 200 screws.
    assert quote["price"] == pytest.approx(200 * 0.12 + 10 * 0.21)
    assert [line["quantity"] for line in quote["lines"]] == [200, 10]
    dry, done = order(ask, BUY, quote)
    assert "draft" in dry["message"]
    assert (done["orderId"], done["total"], done["currency"]) == ("PO-00001, PO-00002", 26.1, "EUR")
    assert done["url"] == "https://inventory.zoho.eu/app/10#/purchaseorders/p1"
    assert {o["status"] for o in zoho.orders} == {"draft"}
    assert len({o["reference_number"] for o in zoho.orders}) == 1
    with pytest.raises(RuntimeError, match="ordered already"):
        order(ask, BUY, quote)


def test_place_orders_marks_it_as_issued(ask, zoho, cart):
    places = dict(BUY, placeOrders=True)
    quote = ask("quote", places, cart=cart(("Texas Instruments", "LM358DR", 10, 1)))
    _, done = order(ask, places, quote)
    assert "placed" in done["message"] and zoho.orders[0]["status"] == "issued"


def test_a_price_in_another_currency_than_the_vendors_is_no_price(ask, zoho, cart):
    assert ask("avail", BUY, vendor="mouser", sku="US-1", count=1)["available"]
    quote = ask("quote", BUY, cart=cart(("mouser", "US-1", 1, 1)))
    assert quote["price"] is None and "no price for" in quote["message"]


def test_no_vendor_no_purchase(ask, zoho):
    said = ask("avail", BUY, vendor="zoho", sku="FREE-1", count=1)
    assert not said["available"] and "no vendor to buy FREE-1 from" in said["reason"]


def test_no_more_than_was_agreed_to(ask, zoho, cart):
    quote = ask("quote", BUY, cart=cart(("Texas Instruments", "LM358DR", 10, 1)))
    dry = ask("order", BUY, cartId=quote["cartId"], dryRun=True)
    zoho.items[1]["purchase_rate"] = 0.5
    with pytest.raises(RuntimeError, match="more than the 2.1 agreed to: nothing was ordered"):
        ask("order", BUY, cartId=quote["cartId"], maxTotal=dry["total"], currency="EUR")
    assert zoho.orders == []


# --- how Zoho is asked ---


def test_open(opened, zoho, system):
    for parameters in (STOCK, BUY):
        assert opened(parameters) == {"url": "https://inventory.zoho.eu/app"}
    assert system.asked == []  # nobody has to be asked for that
    assert opened(STOCK, vendor="mcmaster", sku="91290A113") == {
        "url": "https://inventory.zoho.eu/app/10#/inventory/items/i1",
        "message": "mcmaster 91290A113 is SCR-M3-8 in Zoho Inventory",
    }
    said = opened(STOCK, vendor="mcmaster", sku="nope")
    assert said["url"] == "https://inventory.zoho.eu/app" and "nope" in said["message"]


def test_open_wants_to_know_which_zoho_for_the_whole_and_a_client_for_an_item(opened, zoho):
    canada = dict(STOCK, url="https://inventory.zohocloud.ca", refresh_token="")
    assert opened(canada) == {"url": "https://inventory.zohocloud.ca/app"}
    assert "pc login" in opened(canada, vendor="zoho", sku="FREE-1")["login"]
    # Each of its data centers is a Zoho of its own: not to be guessed.
    assert "pc login" in opened(dict(STOCK, url=""))["login"]


def test_requests_are_few(ask, zoho, system):
    """The list of items is read once, whatever is asked of it, and an access token is asked for once."""
    zoho.per_page = 2
    for sku in ("FREE-1", "FREE-1", "NOPE", "IC-1"):
        ask("avail", STOCK, vendor="zoho", sku=sku, count=1)
    paths = [asked[1].rsplit("/v1", 1)[-1] for asked in system.asked]
    assert zoho.grants == ["refresh_token"]
    assert paths.count("/items") == 3  # five items, two to a page
    assert paths.count("/items/i3") == 1 and paths.count("/organizations") == 1


def test_the_organization(ask, zoho, system):
    for said, asked in (("", "10"), ("Other", "20"), ("20", "20")):
        ask("avail", dict(STOCK, organization=said), vendor="zoho", sku="IC-1", count=1)
        assert system.asked[-1][2]["organization_id"] == asked
    with pytest.raises(RuntimeError, match=r"no organization 'Nope' here: .*Zillum \(10\), Other \(20\)"):
        ask("avail", dict(STOCK, organization="Nope"), vendor="zoho", sku="IC-1", count=1)


@pytest.mark.parametrize(
    "url, api",
    [
        ("inventory.zoho.com", "https://www.zohoapis.com/"),
        ("https://inventory.zoho.com.au/app#/home", "https://www.zohoapis.com.au/"),
        ("https://inventory.zohocloud.ca", "https://www.zohoapis.ca/"),
        ("https://www.zohoapis.in/inventory/v1", "https://www.zohoapis.in/"),
    ],
)
def test_the_data_center(ask, system, url, api):
    asked = []

    def handle(method, url, query, body):
        asked.append(url)
        return 200, {"access_token": "a"} if "oauth" in url else {"organizations": []}

    system.handle = handle
    with pytest.raises(RuntimeError, match="which of your organizations is not known"):
        ask("avail", dict(STOCK, url=url), vendor="zoho", sku="x", count=1)
    assert asked[1].startswith(api), asked


def test_nothing_is_sent_to_an_address_that_is_not_zohos(ask, system):
    with pytest.raises(RuntimeError, match="is not an address of Zoho's"):
        ask("avail", dict(STOCK, url="https://inventory.zoho.example.com"), vendor="zoho", sku="x", count=1)
    assert system.asked == []


def test_what_is_not_set_is_named(ask, system):
    with pytest.raises(RuntimeError, match="'refresh_token' is not set: 'pc login //pub/svc/inventory/zoho:stock'"):
        ask("avail", dict(STOCK, refresh_token=""), vendor="zoho", sku="x", count=1)


# --- logging in ---


def test_login(ask, zoho, user):
    login = user(url=URL, client_id="id", client_secret="secret", code="the-code")
    said = ask("login", {"role": "stock"}, login=login)["result"]
    assert said["parameters"] == CLIENT
    assert "Zillum" in said["message"]
    assert login.asked[1] == ("https://api-console.zoho.eu", ["client_id", "client_secret", "code"])
    # The code is good once, so it is spent once.
    assert zoho.grants.count("authorization_code") == 1
    again = user()
    assert "Already logged in" in ask("login", dict(STOCK), login=again)["result"]["message"] and not again.asked


def test_login_with_a_refresh_token(ask, zoho, user):
    login = user(url=URL, client_id="id", client_secret="secret", refresh_token="refresh")
    assert ask("login", {"role": "stock"}, login=login)["result"]["parameters"] == CLIENT


def test_a_login_that_is_refused(ask, zoho, user):
    with pytest.raises(RuntimeError, match="invalid_code"):
        login = user(url=URL, client_id="id", client_secret="secret", code="an old one")
        ask("login", {"role": "stock"}, login=login)
