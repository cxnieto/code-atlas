from shop.cart import Cart
from shop.prices import with_tax


def test_tax():
    assert with_tax(100) == 107.0


def test_cart():
    assert Cart().add(100).checkout() == 114.49


def test_route(client):
    client.get("/carts/3/total")
