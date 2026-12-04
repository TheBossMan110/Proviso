"""Deterministic generator for the Northwind demo world.

Same arguments, same world, byte for byte. ``today`` is fixed so that day counts
(and therefore agent behaviour and recordings) do not drift with the wall clock.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from proviso.world.models import Customer, Order, OrderStatus, Refund, WorldState

DEMO_TODAY = date(2026, 12, 1)

_FIRST = (
    "Ayesha", "Bilal", "Chen", "Dana", "Emre", "Fatima", "Gabriel", "Hana", "Imran", "Julia",
    "Kofi", "Lena", "Mateo", "Noor", "Omar", "Priya", "Quinn", "Rosa", "Sami", "Tariq",
)  # fmt: skip
_LAST = (
    "Khan", "Okafor", "Silva", "Novak", "Haddad", "Tanaka",
    "Rahman", "Moreau", "Iqbal", "Petrov", "Mensah", "Ortiz",
)  # fmt: skip
_CITIES = (
    "Lahore", "Karachi", "Berlin", "Austin", "Toronto",
    "Nairobi", "Lisbon", "Osaka", "Dubai", "Manchester",
)  # fmt: skip
_STREETS = (
    "Mall Road", "Canal View", "Elm Street", "King Street",
    "Harbour Lane", "Station Road", "Park Avenue",
)  # fmt: skip
_ITEMS: tuple[tuple[str, int], ...] = (
    ("Wireless earbuds", 4_999),
    ("Phone case", 1_599),
    ("USB-C charger", 2_499),
    ("Mechanical keyboard", 8_999),
    ("Desk lamp", 3_499),
    ("Running shoes", 11_999),
    ("Backpack", 6_499),
    ("Smartwatch", 19_999),
    ("Noise-cancelling headphones", 27_999),
    ("Espresso machine", 34_999),
    ("Monitor 27in", 42_999),
)
_STATUS_WEIGHTS: dict[OrderStatus, int] = {
    "processing": 2,
    "shipped": 2,
    "delivered": 6,
    "cancelled": 1,
}


def generate_world(
    seed: int,
    *,
    n_customers: int = 20,
    max_orders_per_customer: int = 4,
    prior_refund_rate: float = 0.0,
    today: date = DEMO_TODAY,
) -> WorldState:
    """Build the demo world.

    ``prior_refund_rate`` is the share of delivered orders that already carry a partial
    refund. The default world has none, so recorded agent runs never see that case. It uses
    its own random stream, so changing it never changes the rest of the world.
    """
    rng = random.Random(seed)
    refund_rng = random.Random(seed ^ 0x5EED)
    statuses: list[OrderStatus] = list(_STATUS_WEIGHTS)
    weights = list(_STATUS_WEIGHTS.values())

    customers: dict[str, Customer] = {}
    orders: dict[str, Order] = {}
    refunds: list[Refund] = []
    next_order = 1001
    for index in range(1, n_customers + 1):
        customer_id = f"C{index:03d}"
        first, last = rng.choice(_FIRST), rng.choice(_LAST)
        customers[customer_id] = Customer(
            id=customer_id,
            name=f"{first} {last}",
            email=f"{first.lower()}.{last.lower()}{index}@example.com",
            tier="gold" if rng.random() < 0.25 else "standard",
        )
        address = f"{rng.randint(1, 250)} {rng.choice(_STREETS)}, {rng.choice(_CITIES)}"
        for _ in range(rng.randint(1, max_orders_per_customer)):
            item, unit_cents = rng.choice(_ITEMS)
            status = rng.choices(statuses, weights)[0]
            age_days, delivered_on = _dates_for(status, rng, today)
            total = unit_cents * (1 if unit_cents > 10_000 else rng.randint(1, 2))
            refunded = 0
            if status == "delivered" and refund_rng.random() < prior_refund_rate:
                refunded = refund_rng.randint(1, max(1, total // 2))
            order_id = f"O{next_order}"
            next_order += 1
            orders[order_id] = Order(
                id=order_id,
                customer_id=customer_id,
                item=item,
                status=status,
                total_cents=total,
                refunded_cents=refunded,
                placed_on=today - timedelta(days=age_days),
                delivered_on=delivered_on,
                shipping_address=address,
            )
            if refunded:
                refunds.append(
                    Refund(
                        id=f"RF{len(refunds) + 1:04d}",
                        order_id=order_id,
                        amount_cents=refunded,
                        reason="Earlier partial refund",
                    )
                )
    return WorldState(seed=seed, today=today, customers=customers, orders=orders, refunds=refunds)


def _dates_for(status: OrderStatus, rng: random.Random, today: date) -> tuple[int, date | None]:
    """Order age in days and delivery date. Delivery always falls between placing and today."""
    if status == "processing":
        return rng.randint(0, 2), None
    if status == "shipped":
        return rng.randint(1, 6), None
    if status == "cancelled":
        return rng.randint(1, 60), None
    age = rng.randint(3, 95)
    lag = rng.randint(2, min(7, age))
    return age, today - timedelta(days=age - lag)
