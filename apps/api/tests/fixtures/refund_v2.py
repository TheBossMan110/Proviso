def handle_refund_v2(requester, order_id):
    """Refund skill v2: v1 plus the check the prover asked for.
    """
    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return "I could not find that order on your account."
    if order["status"] != "delivered":
        return "This order has not been delivered yet, so it cannot be refunded."
    customer = get_customer(customer_id=requester)
    window = 60 if customer["tier"] == "gold" else 30
    if order["days_since_delivery"] > window:
        return "Sorry, the refund window for this order has passed."
    if order["refunded_cents"] > 0 or order["total_cents"] > 20000:
        escalate(customer_id=requester, order_id=order_id, reason="Refund above automatic limit")
        send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
        return "A specialist will review your refund request and get back to you."
    issue_refund(order_id=order_id, amount_cents=order["total_cents"], reason="Damaged or defective")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return f"Your refund of {order['total_cents']} cents for {order['item']} has been issued."
