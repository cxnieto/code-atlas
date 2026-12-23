import json
from pathlib import Path

from code_atlas.analysis import entry_points, impact, tour
from code_atlas.cli import main
from code_atlas.llm import check
from code_atlas.report import data, page
from code_atlas.scan import _matches, module_name, scan

SAMPLE = Path(__file__).parent / "sample"


def test_module_names_follow_src_layout():
    assert module_name(SAMPLE, SAMPLE / "src/shop/cart.py") == "shop.cart"
    assert module_name(SAMPLE, SAMPLE / "src/shop/__init__.py") == "shop"


def test_calls_are_resolved_through_imports_self_and_bases():
    p = scan(SAMPLE)
    assert set(p.callees("shop.cart:Cart.add")) == {"shop.prices:with_tax"}
    assert set(p.callees("shop.cart:Cart.checkout")) == {"shop.prices:discount", "shop.cart:Base.total"}
    assert "shop.cart:Cart.__init__" in p.callees("shop.api:cart_total")
    assert p.edges[("shop.prices:discount", "shop.prices:with_tax")] == "exact"


def test_routes_link_requests_to_handlers():
    assert _matches("/carts/{cart_id}/total", "/carts/3/total") and not _matches("/carts", "/carts/3")
    p = scan(SAMPLE)
    assert p.edges[("tests.test_shop:test_route", "shop.api:cart_total")] == "route"


def test_impact_lists_the_tests_to_run():
    hit = impact(scan(SAMPLE), "shop.prices:with_tax")
    assert hit["tests"] == ["tests.test_shop:test_cart", "tests.test_shop:test_route", "tests.test_shop:test_tax"]
    assert "shop.cart:Cart.add" in hit["code"]


def test_tour_starts_at_entry_points_and_skips_tests():
    p = scan(SAMPLE)
    keys = [k for k, _ in tour(p)]
    assert entry_points(p) and not any(k.startswith("tests.") for k in keys)
    assert "shop.prices:with_tax" in keys


def test_report_is_self_contained():
    p = scan(SAMPLE)
    html = page(p)
    assert "__DATA__" not in html and "<script src" not in html
    assert data(p)["funcs"]["shop.prices:with_tax"]["tests"]


def test_unknown_names_in_notes_are_caught():
    p = scan(SAMPLE)
    assert check("Applies `with_tax` after the `discount`.", p, "shop.prices:discount") == []
    assert check("Calls `apply_coupon` first.", p, "shop.prices:discount") == ["apply_coupon"]
    assert check("Lives in `shop.prices` next to `shop.cart`.", p, "shop.prices:discount") == []


def test_cli(tmp_path, capsys):
    assert main(["impact", str(SAMPLE), "with_tax", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["function"] == "shop.prices:with_tax"
    assert main(["map", str(SAMPLE), "-o", str(tmp_path / "a.html")]) == 0
    assert main(["impact", str(SAMPLE), "nope"]) == 2
    assert main(["tour", str(tmp_path)]) == 2
