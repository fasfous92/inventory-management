"""
Tests for restocking API endpoints.
"""
from datetime import datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restock_orders():
    """Submitted orders live in memory, so reset them around each test."""
    main.restock_orders.clear()
    yield
    main.restock_orders.clear()


def place(client, items, budget=10000):
    return client.post("/api/restocking/orders", json={
        "budget": budget,
        "items": [{"sku": sku, "quantity": qty} for sku, qty in items]
    })


class TestRestockingEndpoints:
    """Test suite for restocking endpoints."""

    def test_demand_includes_price_and_lead_time(self, client):
        """Test that every forecast has the fields restocking needs."""
        data = client.get("/api/demand").json()
        assert len(data) > 0
        for forecast in data:
            assert forecast["unit_cost"] > 0
            assert forecast["lead_time_days"] > 0

    def test_no_orders_initially(self, client):
        """Test that the submitted order list starts empty."""
        response = client.get("/api/restocking/orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_order(self, client):
        """Test totals, lead time and delivery date of a new order."""
        response = place(client, [("WDG-001", 150), ("GSK-203", 100)])
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"] == "RST-0001"
        assert order["status"] == "Submitted"
        assert abs(order["total_value"] - (150 * 24.99 + 100 * 12.75)) < 0.01
        # Lead time is that of the slowest item (10 vs 7 days)
        assert order["lead_time_days"] == 10
        placed = datetime.fromisoformat(order["order_date"])
        due = datetime.fromisoformat(order["expected_delivery"])
        assert due - placed == timedelta(days=10)

    def test_order_total_equal_to_budget_is_accepted(self, client):
        """Test that spending the exact budget is allowed."""
        assert place(client, [("WDG-001", 3)], budget=74.97).status_code == 201

    def test_orders_listed_newest_first(self, client):
        """Test ordering of the submitted order list."""
        place(client, [("WDG-001", 1)])
        place(client, [("GSK-203", 1)])

        data = client.get("/api/restocking/orders").json()
        assert [o["order_number"] for o in data] == ["RST-0002", "RST-0001"]

    def test_restock_orders_do_not_change_customer_orders(self, client):
        """Test that restocking stays out of customer order data."""
        before = client.get("/api/dashboard/summary").json()
        place(client, [("WDG-001", 10)])
        assert client.get("/api/dashboard/summary").json() == before

    @pytest.mark.parametrize("items, budget", [
        ([], 10000),                                  # no items
        ([("NOPE-000", 1)], 10000),                   # unknown SKU
        ([("WDG-001", 1), ("WDG-001", 1)], 10000),    # duplicate SKU
        ([("WDG-001", 0)], 10000),                    # quantity below 1
        ([("WDG-001", 151)], 10000),                  # above demand growth
        ([("MTR-304", 1)], 10000),                    # falling demand
        ([("WDG-001", 10)], 100),                     # over budget
    ])
    def test_invalid_orders_rejected(self, client, items, budget):
        """Test that invalid orders return 400 and are not stored."""
        response = place(client, items, budget)
        assert response.status_code == 400
        assert "detail" in response.json()
        assert client.get("/api/restocking/orders").json() == []

    @pytest.mark.parametrize("budget", ["NaN", "Infinity"])
    def test_non_finite_budget_rejected(self, client, budget):
        """Test that a non-finite budget cannot bypass the budget check."""
        response = client.post(
            "/api/restocking/orders",
            content='{"budget": %s, "items": [{"sku": "WDG-001", "quantity": 1}]}' % budget,
            headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 400

    def test_submitted_quantities_reduce_what_can_be_ordered(self, client):
        """Test that the same demand cannot be ordered twice."""
        assert place(client, [("WDG-001", 100)]).status_code == 201

        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        assert forecasts["WDG-001"]["ordered_quantity"] == 100
        assert forecasts["GSK-203"]["ordered_quantity"] == 0

        # 150 units of growth, 100 ordered: 51 is too many, 50 is the rest
        assert place(client, [("WDG-001", 51)]).status_code == 400
        assert place(client, [("WDG-001", 50)]).status_code == 201
        assert place(client, [("WDG-001", 1)]).status_code == 400

