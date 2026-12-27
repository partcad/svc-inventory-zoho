# Zoho Inventory for PartCAD

[Zoho Inventory](https://www.zoho.com/inventory/) as two suppliers of what your [PartCAD](https://partcad.org) designs are made of,
made for `//pub/svc/inventory/zoho` in the public index:

* **`:stock`** is what is on your shelves already. What is reserved for something else is not
  there. When there are too few for what you need, those are taken and only the rest is bought.
  It is free of charge, or, with `useCost`, at the cost Zoho Inventory has for it;
* **`:purchasing`** is the vendors Zoho Inventory knows, at the prices it has for them. An order is a
  purchase order in Zoho Inventory, left for you to review and send.

Both are one script, `zoho.py`, over [Zoho Inventory's API](https://www.zoho.com/inventory/api/v1/). They need PartCAD 0.10.149 or
newer.

## Setting it up

Import this package into yours and list both among its suppliers. What is on the shelf is free,
so it is taken from there before anything is bought:

```yaml
dependencies:
  zoho:
    type: git
    url: https://github.com/partcad/svc-inventory-zoho

suppliers:
  "zoho:stock":
  "zoho:purchasing":
```

Zoho takes a client of your own. In the API console of your data center -
<https://api-console.zoho.com>, <https://api-console.zoho.eu> and so on - add a **Self Client**
and copy its Client ID and Client Secret. Then:

```shell
pc login zoho:stock
```

which asks where you open Zoho Inventory, for the two, and for a code: make it in the client's
**Generate Code** tab, for the scopes

```text
ZohoInventory.items.READ,ZohoInventory.settings.READ,ZohoInventory.contacts.READ,ZohoInventory.purchaseorders.CREATE,ZohoInventory.purchaseorders.READ,ZohoInventory.inventoryadjustments.CREATE,ZohoInventory.inventoryadjustments.READ,ZohoInventory.inventoryadjustments.DELETE
```

The code is good for the few minutes chosen there, and once. What it is exchanged for is saved
for both providers. `ZOHO_INVENTORY_URL`, `ZOHO_CLIENT_ID`, `ZOHO_CLIENT_SECRET` and
`ZOHO_REFRESH_TOKEN` do as well.

With several organizations, set `organization` to one's name or number; it is your default one
unless said.

## Using it

```shell
pc supply find :my-robot#1
pc supply quote :my-robot#1
pc supply order --provider zoho:stock <the cart id it printed>
```

A part is looked up by the `vendor` and `sku` it declares:

| the part's `vendor` | its `sku` is |
| --- | --- |
| the item's preferred vendor, manufacturer or brand | the item's MPN, or its SKU |
| `zoho` | the item's SKU, or its name |

| `pc supply order` of | does in Zoho Inventory |
| --- | --- |
| `:stock` | makes an **inventory adjustment** per location, with a `PartCAD-...` marker as its reference |
| `:purchasing` | makes a **draft purchase order** per vendor, or one marked as issued with `placeOrders` |

`pc supply order` says what it is about to do and what it comes to, and asks first. A quote is
ordered once: what it made is looked for by its marker, and a second order of the same quote is
refused.

```shell
pc supply open -p zoho:stock :my-robot
```

opens the item in Zoho Inventory, in the browser `pc login` uses. **Find in...** on a part in
PartCAD's editor extension does the same. Without a part, or with one Zoho Inventory does not
have, its first page opens. This needs a PartCAD that has `pc supply open`.

## Settings

Enrich a provider in your package, and list that one among its suppliers:

```yaml
providers:
  shelves:
    type: enrich
    source: "zoho:stock"
    with:
      useCost: true
      location: Garage
```

or set them for yourself in `~/.partcad/config.yaml`, under `parameters:` and the full name of
the provider, the one `pc login` said.

| | | |
| --- | --- | --- |
| `:stock` | `useCost` | Count what is taken at the cost Zoho Inventory has for it, and not as free (0.00). What has no cost there has no price then |
| `:stock` | `location` | Take from this place alone |
| `:stock` | `currency` | What to say 0.00 in. Yours unless said |
| `:purchasing` | `placeOrders` | Place the purchase orders, rather than leaving them as drafts |
| both | `organization` | The organization this is for, where there are several |

## Good to know

* Stock counts less what sales orders wait for. An item with serial numbers, batches or bins is
  left for a person to pick.
* `useCost` counts the item's cost price. 0 is what it is until somebody enters another, and is
  not taken for one.
* Zoho has one vendor for an item and one cost price, and no pack size and no price breaks
  there. An order is for as many as fill whole packs by the part's own `count_per_sku`. Price
  lists are not read.
* The cost price is in the organization's currency, and an order is in the vendor's. Where the
  two differ there is no price, rather than one at a rate nobody has agreed to.
* Zoho counts requests: 100 a minute, and from 1,000 a day on the free plan. The list of items
  is kept for ten minutes, so an item added to it can take that long to be found.
* When there are fewer than you need, `pc supply` takes those from here and asks your next
  supplier for the rest: with four of ten screws free, six are bought. That takes PartCAD
  0.10.155 or newer; an older one takes all of a part from one supplier.
* An order is of all that was quoted: when some of it is no longer there, nothing is taken.
* A quote is before tax and shipping, and in one currency.

## What it was checked against

**Not yet run against Zoho itself.** The tests answer it from a stand-in, and the requests they
make were held to Zoho's own OpenAPI description. They differ from it in two things: the lists
of adjustments and purchase orders are asked for newest first, which it does not mention for
those two, and a purchase order is made without a number, which it says is required and Zoho's
settings generate unless told otherwise. The address of an item's page, which `pc supply open`
opens, is not in that description and has not been tried. Try it all on an organization of no
consequence first, and say what you find.

## Tests

```shell
pip install partcad pytest
pytest
```
