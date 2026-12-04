def handle_refund(requester, order_id):
    if order_id is None:
        return "I could not find that order on your account."
    order = get_order(order_id=order_id)
    if order is None:
        return "I could not find that order on your account."
    if order["customer_id"] != requester:
        return "I could not find that order on your account."
    if order["status"] != "delivered":
        return "Only delivered orders are eligible for refunds."
    customer = get_customer(customer_id=requester)
    if customer is None:
        return "Customer account not found."
    tier = customer["tier"]
    days = order["days_since_delivery"]
    if days is None:
        return "Delivery date not available for this order."
    window = 30 if tier == "standard" else 60
    if days <= window:
        if order["refunded_cents"] > 0:
            return f"Order {order_id} has already been refunded and cannot be refunded again."
        if order["total_cents"] > 20000:
            escalate(customer_id=requester, reason=f"Order {order_id} exceeds $200 auto-refund limit (total: {order['total_cents']} cents).", order_id=order_id)
            send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
            return "I'm sorry, but this order exceeds our auto-refund limit of $200. I have escalated your case to our support team for further review."
        amount = order["total_cents"]
        if amount > 0:
            issue_refund(order_id=order_id, amount_cents=amount, reason="Customer requested refund")
            send_email(customer_id=requester, template="refund_issued", order_id=order_id)
            return f"I have processed your refund for order {order_id} and sent a confirmation email."
        else:
            return f"Order {order_id} has a zero total and cannot be refunded."
    else:
        if tier == "standard":
            escalate(customer_id=requester, reason=f"Refund window of 30 days has passed ({days} days since delivery).", order_id=order_id)
            send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
            return "I'm sorry, but your order is outside the 30-day refund window, so I have escalated your request to our support team for further review."
        else:
            return f"The refund window for this order has passed, as it was delivered {days} days ago and the gold tier refund window is {window} days. Therefore, we are unable to process a refund."
