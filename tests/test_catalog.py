from taas_mcp.server import ToolCatalog


def test_read_only_hides_write_tools():
    catalog = ToolCatalog()
    visible = catalog.load(
        [
            {"name": "get_balances", "capability": "READ"},
            {"name": "place_order", "capability": "WRITE"},
        ],
        read_only=True,
    )
    assert {e["name"] for e in visible} == {"get_balances"}
    assert not catalog.known("place_order")
    assert catalog.hidden_write("place_order")
    assert not catalog.hidden_write("get_balances")


def test_writes_visible_when_not_read_only():
    catalog = ToolCatalog()
    visible = catalog.load(
        [
            {"name": "get_balances", "capability": "READ"},
            {"name": "place_order", "capability": "WRITE"},
        ],
        read_only=False,
    )
    assert {e["name"] for e in visible} == {"get_balances", "place_order"}


def test_is_write_detection():
    catalog = ToolCatalog()
    catalog.load(
        [
            {"name": "get_balances", "capability": "READ"},
            {"name": "place_order", "capability": "WRITE"},
        ],
        read_only=False,
    )
    assert catalog.is_write("place_order")
    assert not catalog.is_write("get_balances")
    # Unknown tools are treated as non-writes (and rejected elsewhere).
    assert not catalog.is_write("unknown_tool")


def test_entries_without_name_are_skipped():
    catalog = ToolCatalog()
    visible = catalog.load(
        [{"capability": "READ"}, {"name": "get_balances", "capability": "READ"}],
        read_only=False,
    )
    assert {e["name"] for e in visible} == {"get_balances"}
