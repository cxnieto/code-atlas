from code_atlas.scan import scan

FILES = {
    "src/shop/__init__.py": "from .store import Store\n",
    "src/shop/store.py": """
from dataclasses import dataclass

@dataclass
class Item:
    price: float

    @property
    def taxed(self):
        return self.price * 1.07

class Store:
    def __init__(self, items: "list[Item] | None" = None):
        self.items = items or []

    def add(self, item):
        self.items.append(item)

    def get(self, name):
        return name

    def total(self):
        return sum(item.taxed for item in self.items)

class Archive:
    def __init__(self, store: Store):
        self.store = store

    def add(self, item):
        self.store.add(item)

    @classmethod
    def new(cls):
        return cls(Store())

class Shout:
    def __call__(self, text):
        return text.upper()
""",
    "src/shop/use.py": """
from shop import Store
from .store import Archive, Shout

def opened() -> Store:
    return Store()

def fill():
    opened().add(1)
    {}.get("a")

def shout():
    say = Shout()
    return say("a")
""",
    "tests/conftest.py": "import pytest\nfrom shop import Store\n\n@pytest.fixture\ndef store():\n    yield Store()\n",
    "tests/test_store.py": "from run_all import check\n\ndef test_total(store):\n    store.total()\n    check()\n",
    "evals/run_all.py": "def check():\n    return True\n",
}


def test_types_find_the_real_target_of_a_call(tmp_path):
    for name, text in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    p = scan(tmp_path)
    store = "shop.store:Store"
    assert p.callees("shop.store:Archive.add") == [f"{store}.add"]
    assert p.callees("shop.store:Archive.new") == ["shop.store:Archive.__init__", f"{store}.__init__"]
    assert p.callees(f"{store}.total") == ["shop.store:Item.taxed"]
    assert p.callees("shop.use:opened") == [f"{store}.__init__"]
    assert p.callees("shop.use:fill") == [f"{store}.add", "shop.use:opened"]
    assert p.callees("shop.use:shout") == ["shop.store:Shout.__call__"]
    assert p.callees("tests.test_store:test_total") == ["evals.run_all:check", f"{store}.total"]
    assert set(p.edges.values()) == {"exact"}
