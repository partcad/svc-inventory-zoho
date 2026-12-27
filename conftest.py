#
# PartCAD inventory plugins, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Runs the plugin the way PartCAD does, against a system that is a table.

A plugin is run by PartCAD's 'wrapper_plugin' with 'partcad_inventory' among its
globals. The tests get that from the same place: $PARTCAD_WRAPPERS when it is
set, else the 'partcad' that is installed ('pip install --no-deps partcad' is
enough: only a few files of it are needed), else a PartCAD checkout beside this
one.
"""

import importlib.util
import json
import os
import runpy
import sys
import urllib.error
import urllib.parse

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, os.path.basename(HERE).rsplit("-", 1)[-1] + ".py")
for _name in ("inventree", "erpnext", "odoo", "zoho"):  # whatever the checkout is called
    if os.path.exists(os.path.join(HERE, _name + ".py")):
        SCRIPT = os.path.join(HERE, _name + ".py")


def _wrappers():
    said = os.environ.get("PARTCAD_WRAPPERS")
    if said:
        return said
    try:
        spec = importlib.util.find_spec("partcad")
    except (ImportError, ValueError):
        spec = None
    if spec is not None and spec.origin:
        return os.path.join(os.path.dirname(spec.origin), "wrappers")
    return os.path.join(HERE, os.pardir, "partcad", "src", "partcad", "wrappers")


_PATH = os.path.abspath(_wrappers())
if not os.path.exists(os.path.join(_PATH, "plugin_inventory.py")):
    raise RuntimeError(
        "PartCAD's plugin_inventory.py is not in %s: install partcad 0.10.149 or newer, or set PARTCAD_WRAPPERS" % _PATH
    )
if _PATH not in sys.path:
    sys.path.insert(0, _PATH)

import plugin_callbacks  # noqa: E402
import plugin_inventory  # noqa: E402
import plugin_models  # noqa: E402


class _Answer:
    """What urllib hands back, as far as the plugin reads it."""

    def __init__(self, url, status, body):
        self.status = status
        self.headers = {"content-type": "application/json"}
        self.url = url
        self.body = body

    def read(self):
        return self.body

    def geturl(self):
        return self.url

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *said):
        return False


class System:
    """The inventory system: a test's own answers it, 'handle(method, url, query, body) -> (status, JSON)'.

    'asked' is every request there was, as (method, path, query, body), and
    'wrote' the ones that may change something, which are never repeated.
    """

    def __init__(self):
        self.asked = []
        self.wrote = []
        self.headers = []
        self.handle = None

    def _open(self, request, writes):
        split = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(split.query, keep_blank_values=True))
        body = json.loads(request.data.decode("utf-8")) if request.data else None
        asked = (request.get_method(), split.path, query, body)
        self.asked.append(asked)
        self.headers.append(dict(request.header_items()))
        if writes:
            self.wrote.append(asked)
        said = self.handle(request.get_method(), request.full_url.split("?")[0], query, body)
        if isinstance(said, Exception):
            raise said
        status, answer = said
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode("utf-8")
        answered = _Answer(request.full_url, status, data)
        if status >= 300:
            raise urllib.error.HTTPError(request.full_url, status, "", answered.headers, answered)
        return answered


class _Opener:
    def __init__(self, system, writes):
        self.system = system
        self.writes = writes

    def open(self, request, timeout=None):
        return self.system._open(request, self.writes)


@pytest.fixture
def system(monkeypatch, tmp_path):
    """The System the plugin talks to, instead of the network; and a cache directory of the test's own."""
    made = System()
    monkeypatch.setattr(plugin_models, "_OPENER", _Opener(made, False))
    monkeypatch.setattr(plugin_inventory, "_ONCE", _Opener(made, True))
    monkeypatch.setattr(plugin_models.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    for name in list(os.environ):
        if name.startswith(("INVENTREE_", "ERPNEXT_", "ODOO_", "ZOHO_")):
            monkeypatch.delenv(name)
    return made


def _run(api, parameters, login=None, **request):
    request = dict(request, api=api, parameters=parameters)
    callback = plugin_callbacks.InventoryCallback(request, login)
    return runpy.run_path(SCRIPT, {"request": request, "partcad_inventory": callback}, run_name=api)["output"]


@pytest.fixture
def ask(system):
    """Runs one api of the script the way PartCAD's wrapper does: ask('avail', parameters, vendor=..., sku=...)."""
    return _run


@pytest.fixture
def pieces():
    """Skips on a PartCAD older than the one that asks a supplier how many there are when there are too few."""
    if not hasattr(plugin_inventory.Line, "pieces_in"):
        pytest.skip("this PartCAD takes all of a part from one supplier: 0.10.155 is the first that does not")


@pytest.fixture
def opened(system):
    """What 'open' answers, asked the way 'pc supply open' has PartCAD ask it: opened(parameters, vendor=..., sku=...)."""
    if not hasattr(plugin_inventory.Inventory, "open"):
        pytest.skip("the PartCAD these tests run beside has no 'pc supply open': it never asks")
    return lambda parameters, **item: _run("open", parameters, **{"vendor": None, "sku": None, **item})


@pytest.fixture
def cart():
    """A cart as PartCAD puts one together, of (vendor, sku, how many parts, how many of them to a SKU)."""

    def made(*rows):
        parts, skus = {}, []
        for vendor, sku, count, per_sku in rows:
            name = "//test:%s-%s" % (vendor, sku)
            parts[name] = {"vendor": vendor, "sku": sku, "count": count, "count_per_sku": per_sku}
            skus.append({"vendor": vendor, "sku": sku, "count": -(-count // per_sku), "parts": [name]})
        return {"parts": parts, "skus": skus, "qos": None}

    return made


class _Login:
    """'partcad_login', with a user who answers what they are asked from 'values'."""

    def __init__(self, **values):
        self.values = values
        self.non_interactive = False
        self.asked = []

    def open_browser(self, url, capture, **more):
        names = [one["name"] for one in capture]
        self.asked.append((url, names))
        missing = [name for name in names if name not in self.values]
        assert not missing, "nobody said what to answer to %s" % missing
        return {name: self.values[name] for name in names}


@pytest.fixture
def user():
    return _Login
