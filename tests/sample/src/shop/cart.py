from . import prices
from .prices import discount


class Base:
    def total(self):
        return sum(self.items)


class Cart(Base):
    def __init__(self):
        self.items = []

    def add(self, amount):
        self.items.append(prices.with_tax(amount))
        return self

    def checkout(self, pct=0):
        return discount(self.total(), pct)
