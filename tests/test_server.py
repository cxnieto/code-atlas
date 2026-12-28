from pathlib import Path

import pytest
from mcp import Client

from code_atlas.server import mcp

SAMPLE = {"project_path": str(Path(__file__).parent / "sample")}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    async with Client(mcp) as c:
        yield c


@pytest.mark.anyio
async def test_an_agent_learns_which_tests_to_run(client):
    said = (await client.call_tool("what_breaks", {"function": "with_tax", **SAMPLE})).structured_content
    assert said["function"] == "shop.prices:with_tax" and said["at"].startswith("src/shop/prices.py:")
    assert "tests.test_shop:test_tax" in said["tests"] and "shop.cart:Cart.add" in said["code"]


@pytest.mark.anyio
async def test_reads_only_one_function(client):
    said = (await client.call_tool("read_function", {"function": "Cart.checkout", **SAMPLE})).structured_content
    assert said["code"].lstrip().startswith("def checkout") and "shop.prices:discount" in said["calls"]


@pytest.mark.anyio
async def test_a_wrong_name_is_an_error_that_explains_itself(client):
    said = await client.call_tool("what_breaks", {"function": "nothing_like_it", **SAMPLE})
    assert said.is_error and "0 functions" in said.content[0].text
