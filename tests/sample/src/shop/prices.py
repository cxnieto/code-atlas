TAX = 0.07


def with_tax(amount):
    return round(amount * (1 + TAX), 2)


def discount(amount, pct):
    return with_tax(amount * (1 - pct))
