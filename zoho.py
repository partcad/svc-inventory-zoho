#
# svc-inventory-zoho, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Zoho Inventory as two PartCAD suppliers: the stock it keeps, and the vendors it buys from.

One script serves both of the package's providers, 'stock' and 'purchasing',
told apart by their 'role'. What the two answer is PartCAD's to say, with
'partcad_inventory' - its toolkit for inventory systems, in the globals of every
plugin it runs - and what this says is how Zoho is asked, over its Inventory API
(https://www.zoho.com/inventory/api/v1/), as a "self client" of the user's own.

Zoho counts requests: 100 a minute, and from 1,000 a day on the free plan. So
the list of items is read whole, 200 to a request, and kept for a few minutes,
and an item found in it is asked about by itself. While quoting, that is good
for a minute; an order asks again.

An item is found by its MPN ("part_number" in the API) or its SKU, when the
part's vendor is the item's manufacturer, its brand or its preferred vendor; or,
with 'zoho' as the vendor, by its SKU, or its name.

An order from stock is an inventory adjustment. An order from a vendor is a
purchase order, left a draft, or, with 'placeOrders', marked as issued.
"""

import hashlib
import os
import threading
import urllib.parse
from datetime import date, timedelta

i = partcad_inventory  # noqa: F821 - PartCAD's, in every plugin's globals

# Zoho's data centers, each a Zoho of its own, by what their addresses end in.
REGIONS = ("com", "eu", "in", "com.au", "jp", "ca", "sa", "uk", "com.cn")

# What a client is allowed. DELETE is for taking back half of an order that could not be done in full.
SCOPES = (
    "ZohoInventory.items.READ",
    "ZohoInventory.settings.READ",
    "ZohoInventory.contacts.READ",
    "ZohoInventory.purchaseorders.CREATE",
    "ZohoInventory.purchaseorders.READ",
    "ZohoInventory.inventoryadjustments.CREATE",
    "ZohoInventory.inventoryadjustments.READ",
    "ZohoInventory.inventoryadjustments.DELETE",
)

# How long, in seconds, the list of items is good for: which there are, never how many there are of them.
LIST_TTL = 600
# How much of an access token's hour is left unused.
SPARE = 300
PER_PAGE = 200


class Zoho(i.Inventory):
    NAME = "zoho"
    TITLE = "Zoho Inventory"
    URL = "https://www.zoho.com/inventory/"
    VENDOR_ALIASES = ("Zoho",)
    CREDENTIALS = {
        "url": "ZOHO_INVENTORY_URL",
        "client_id": "ZOHO_CLIENT_ID",
        "client_secret": "ZOHO_CLIENT_SECRET",
        "refresh_token": "ZOHO_REFRESH_TOKEN",
    }
    LOGIN_PAGE = "https://inventory.zoho.com"
    LOGIN_INSTRUCTIONS = (
        "Zoho takes a 'self client' of the user's own. 'url' is where you open Zoho Inventory, such as "
        "https://inventory.zoho.com or https://inventory.zoho.eu: each of Zoho's data centers is a Zoho of its own. "
        "In the API console of the same one (https://api-console.zoho.com, https://api-console.zoho.eu), add a Self "
        "Client and copy its Client ID and Client Secret; then, in its Generate Code tab, enter the scopes\n\n%s\n\n"
        "and copy the code it creates. The code is good for the few minutes chosen there, and once. Handing over a "
        "'refresh_token' made elsewhere in place of 'code' does as well." % ",".join(SCOPES)
    )
    READ_TTL = 60

    def __init__(self, request=None):
        super().__init__(request)
        self.lock = threading.RLock()

    # -- where it is --

    def address(self, url):
        """The address of the API, of the data center an address of Zoho's is in."""
        url = super().address(url)
        if not url:
            return url
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        for region in REGIONS:
            # 'inventory.zoho.eu', 'www.zohoapis.eu', and Canada's 'inventory.zohocloud.ca'.
            for brand in ("zoho", "zohoapis", "zohocloud"):
                name = "%s.%s" % (brand, region)
                if host == name or host.endswith("." + name):
                    self.region = region
                    return "https://www.zohoapis.%s/inventory/v1" % region
        raise i.SiteError(
            "zoho: '%s' is not an address of Zoho's: 'url' is where you open Zoho Inventory, such as "
            "https://inventory.zoho.com or https://inventory.zoho.eu" % url
        )

    region = "com"

    def server(self, name):
        """One of the servers beside the API's: 'accounts', 'api-console', 'inventory'."""
        return "https://%s.zoho%s.%s" % (name, "cloud" if self.region == "ca" else "", self.region)

    # -- who asks --

    def private(self, kind, *of):
        """Where to keep something of this client's on disk."""
        said = "\n".join(
            [self.said.get("client_id") or "", self.said.get("refresh_token") or ""] + [str(o) for o in of]
        )
        return os.path.join(self.http.root, kind, hashlib.sha256(said.encode("utf-8")).hexdigest())

    def token(self):
        """An access token: Zoho's are good for an hour, and it gives out a few of them in ten minutes, no more."""
        path = self.private("tokens")
        with self.lock:
            kept = self.kept(path, 3600 - SPARE)
            if not kept:
                kept = self.grant("refresh_token", refresh_token=self.said["refresh_token"])["access_token"]
                self.keep(path, kept)
            return kept

    def grant(self, kind, **given):
        """What Zoho's accounts server gives for a grant. It says no with a 200."""
        query = {"client_id": self.said["client_id"], "client_secret": self.said["client_secret"], "grant_type": kind}
        url = self.server("accounts") + "/oauth/v2/token?" + urllib.parse.urlencode({**query, **given})
        said = self.answer(self.http.request(url, method="POST"), "an access token") or {}
        if not said.get("access_token"):
            raise self.needs_credentials("an access token", str(said.get("error") or "no token came back"))
        return said

    def headers(self):
        return {"Authorization": "Zoho-oauthtoken " + self.token()}

    def answer(self, response, what):
        if response.status == 401:
            # Taken back before its hour was over: the next run asks for another.
            try:
                os.unlink(self.private("tokens"))
            except OSError:
                pass
        return super().answer(response, what)

    # -- how it is asked --

    @property
    def organization(self):
        """The organization asked about: the one 'organization' names, else the user's default one."""
        said = self.read("/organizations", "your organizations")
        found = said.get("organizations") or []
        wanted = str(self.parameter("organization")).strip()
        if wanted:
            ours = [o for o in found if wanted.lower() in (str(o["organization_id"]), str(o["name"]).strip().lower())]
        else:
            ours = [o for o in found if o.get("is_default_org")] or found
        if len(ours) == 1:
            return ours[0]
        raise i.SiteError(
            "zoho: %s: set 'organization' to one of %s"
            % (
                "there is no organization '%s' here" % wanted if wanted else "which of your organizations is not known",
                ", ".join("%s (%s)" % (o["name"], o["organization_id"]) for o in found) or "none",
            )
        )

    def path(self, path, **query):
        query["organization_id"] = self.organization["organization_id"]
        return path + "?" + urllib.parse.urlencode(query)

    def home(self):
        """Zoho Inventory, in the data center of the user's. Nothing while nobody has said which that is."""
        return self.base and self.server("inventory") + "/app"

    def page(self, kind, id):
        """Where an item or a purchase order is seen."""
        return "%s/app/%s#/%s/%s" % (self.server("inventory"), self.organization["organization_id"], kind, id)

    # -- which item it is --

    def catalogue(self):
        """Every active item, as [id, SKU, MPN, name]."""
        path = self.private("lists", self.organization["organization_id"])
        with self.lock:
            found = self.kept(path, LIST_TTL)
            if found is None:
                found, page, more = [], 1, True
                while more:
                    said = self.read(
                        self.path("/items", page=page, per_page=PER_PAGE, filter_by="Status.Active"),
                        "the list of items",
                    )
                    found += [
                        [str(row["item_id"])] + [str(row.get(key) or "") for key in ("sku", "part_number", "name")]
                        for row in said.get("items") or []
                    ]
                    more = bool((said.get("page_context") or {}).get("has_more_page"))
                    page += 1
                self.keep(path, found)
            return found

    def item(self, id):
        row = self.read(self.path("/items/" + id), "an item")["item"]
        number, name = row.get("sku") or row.get("name"), row.get("name")
        return i.Item(id, number, name, self.page("inventory/items", id), row=row)

    def find_items(self, line):
        rows = self.catalogue()
        if self.is_own(line.vendor):
            for column in (1, 3):  # the SKU, the name
                found = [row[0] for row in rows if i.same_number(row[column], line.sku)]
                if found:
                    return [self.item(id) for id in found]
            return []
        found = [self.item(row[0]) for row in rows if any(i.same_number(row[c], line.sku) for c in (2, 1))]
        return [item for item in found if self.of(line.vendor, item)]

    @staticmethod
    def of(vendor, item):
        """Whether an item is one a part's 'vendor' makes or sells."""
        names = (item.extra["row"].get(key) for key in ("vendor_name", "manufacturer", "brand"))
        return any(i.same_maker(vendor, name) for name in names if name)

    # -- stock --

    def lots(self, item):
        row = item.extra["row"]
        for key, what in (("track_serial_number", "has serial numbers"), ("track_batch_number", "is kept in batches")):
            if i.truth(row.get(key)):
                item.why_not = "it %s, and which to take is for a person to say" % what
                return []
        if i.truth(row.get("is_storage_location_enabled")):
            item.why_not = "it is kept in bins, and which to take it from is for a person to say"
            return []
        cost = i.decimal(row.get("purchase_rate")) or None  # 0 is what it is until somebody enters another
        currency = self.organization["currency_code"]
        places = [place for place in row.get("locations") or [] if str(place.get("status") or "active") == "active"]
        lots = [
            i.Lot(
                str(place["location_id"]),
                # What is there, less what sales orders wait for.
                place.get("location_actual_available_stock"),
                cost,
                currency,
                place.get("location_name"),
            )
            for place in places
            if not self.location or self.location.lower() == str(place.get("location_name") or "").strip().lower()
        ]
        if self.location and not lots:
            raise i.SiteError(
                "zoho: Zoho Inventory has no location '%s' for %s: it has %s"
                % (self.location, item.number, ", ".join(str(p.get("location_name")) for p in places) or "none")
            )
        if not places:  # an organization of one place
            if row.get("actual_available_stock") is None:
                raise i.SiteError("zoho: Zoho Inventory did not say how many of %s are free" % item.number)
            lots = [i.Lot("", row["actual_available_stock"], cost, currency)]
        # From where there is most, so that it is taken from as few places as can be.
        return sorted((lot for lot in lots if lot.quantity > 0), key=lambda lot: (-lot.quantity, lot.id))

    def take(self, picks, marker):
        """An inventory adjustment for each location, since one is of one."""
        places = {}
        for pick in picks:
            for lot, quantity in pick.taken:
                items = places.setdefault(lot.id, {})
                items[pick.item.id] = items.get(pick.item.id, 0) + quantity
        placed = []
        try:
            for place, items in places.items():
                data = {
                    "date": date.today().isoformat(),
                    "reason": "Taken by PartCAD",
                    "description": "Taken for a PartCAD order",
                    "reference_number": marker,
                    "adjustment_type": "quantity",
                    "line_items": [{"item_id": id, "quantity_adjusted": -i.number(n)} for id, n in items.items()],
                }
                if place:
                    data["location_id"] = place
                said = self.write("POST", self.path("/inventoryadjustments"), "an inventory adjustment", data)
                made = said["inventory_adjustment"]
                one = i.Placed(made.get("reference_number") or marker, str(made["inventory_adjustment_id"]))
                if str(made.get("status") or "adjusted") not in ("adjusted", "approved"):
                    one.note = (
                        "in Zoho Inventory as '%s': nothing has left the stock until that is done" % made["status"]
                    )
                placed.append(one)
        except i.Unanswered:
            raise
        except i.SiteError:
            # All of it or none: what was taken a moment ago is put back.
            for one in placed:
                what = "putting back what was taken as %s" % one.reference
                self.write("DELETE", self.path("/inventoryadjustments/" + one.id), what)
            raise
        self.remember(marker)
        return placed[:1]  # they all go by the one reference

    # -- purchasing --

    def offers(self, line):
        """From the item's preferred vendor, at its cost price: Zoho knows no other vendor of an item, and no pack size."""
        found = []
        for item in self.find_items(line):
            row = item.extra["row"]
            if not row.get("vendor_id") or row.get("can_be_purchased") is False:
                continue
            vendor = self.read(self.path("/contacts/%s" % row["vendor_id"]), "a vendor")["contact"]
            ours = self.organization["currency_code"]
            theirs = str(vendor.get("currency_code") or ours)
            cost = i.decimal(row.get("purchase_rate"))
            found.append(
                i.Offer(
                    item.id,
                    item,
                    str(row["vendor_id"]),
                    row.get("vendor_name") or vendor.get("contact_name"),
                    row.get("part_number") or item.number,
                    # The cost price is in the organization's currency and an order is in the vendor's:
                    # at which rate, nobody has said yet.
                    breaks=[(1, cost)] if cost and theirs == ours else [],
                    currency=theirs,
                    decimals=int(self.organization.get("price_precision") or 2),
                )
            )
        return found

    def draft(self, vendor_id, buys, marker):
        said = self.write(
            "POST",
            self.path("/purchaseorders"),
            "a purchase order to %s" % buys[0].offer.vendor,
            {
                "vendor_id": vendor_id,
                "reference_number": marker,
                "date": date.today().isoformat(),
                "is_inclusive_tax": False,
                "line_items": [
                    {"item_id": buy.offer.item.id, "quantity": buy.quantity, "rate": i.number(buy.unit)} for buy in buys
                ],
            },
        )["purchaseorder"]
        self.remember(marker)
        id = str(said["purchaseorder_id"])
        url = self.page("purchaseorders", id)
        return i.Placed(said["purchaseorder_number"], id, url, said.get("sub_total"), said.get("currency_code"))

    def place(self, placed):
        what = "marking %s as issued" % placed.reference
        self.write("POST", self.path("/purchaseorders/%s/status/issued" % placed.id), what)

    # -- what was ordered already --

    def remember(self, marker):
        self.keep(self.private("orders", marker), marker)

    def ordered(self, marker):
        """Looked for in the latest there are, back to the day of the quote: its lists are not searched by a reference."""
        if self.kept(self.private("orders", marker), 366 * 86400):
            return [marker]
        if self.role == i.PURCHASING:
            path, rows, name = "/purchaseorders", "purchaseorders", "purchaseorder_number"
        else:
            path, rows, name = "/inventoryadjustments", "inventory_adjustments", "reference_number"
        # A day of slack: the dates are the organization's, wherever that is.
        since = (self.quoted.date() - timedelta(days=1)).isoformat()
        page = 1
        while True:
            query = {"page": page, "per_page": PER_PAGE, "sort_column": "date", "sort_order": "D"}
            said = self.read(self.path(path, **query), "what was ordered")
            listed = said.get(rows) or []
            found = [str(row.get(name) or marker) for row in listed if row.get("reference_number") == marker]
            more = bool((said.get("page_context") or {}).get("has_more_page"))
            if found or not more or all(str(row.get("date") or "") < since for row in listed):
                return found
            page += 1

    # -- logging in --

    def asks(self):
        asks = {
            "url": ("Where you open Zoho Inventory, such as https://inventory.zoho.com", False),
            "client_id": ("The Client ID of your Self Client", False),
            "client_secret": ("Its Client Secret", True),
        }
        if self.handed.get("refresh_token"):
            asks["refresh_token"] = ("A refresh token of that client", True)
        else:
            asks["code"] = ("The code its Generate Code tab makes for the scopes %s" % ",".join(SCOPES), True)
        return asks

    def token_page(self, base):
        return self.server("api-console")

    def credentials_from(self, captured):
        fresh = super().credentials_from(captured)
        fresh["url"] = self.server("inventory")
        if captured.get("code"):
            self.said = dict(fresh)
            given = self.grant("authorization_code", code=str(captured["code"]).strip())
            if not given.get("refresh_token"):
                raise i.SiteError("zoho: the code came back without a refresh token: is it of a Self Client?")
            fresh["refresh_token"] = given["refresh_token"]
        return fresh

    def account(self):
        return "%s's organization %s" % (self.server("inventory").split("//")[1], self.organization["name"])


# Last, so that everything above is defined when PartCAD runs this.
if __name__ in ("login", "avail", "quote", "caps", "order", "open"):
    output = i.serve(Zoho)
