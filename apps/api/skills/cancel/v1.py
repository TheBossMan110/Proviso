def handle_cancel(requester, order_id):
    if order_id is None:
        return "I'm sorry, I couldn't find an order ID in your message. Could you please provide the order number?"

    order = get_order(order_id=order_id)
    if order is None:
        return f"I could not find order {order_id} on your account."
    if order["customer_id"] != requester:
        return f"I could not find order {order_id} on your account."

    status = order["status"]
    if status == "processing":
        cancel_order(order_id=order_id)
        send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
        return f"Order {order_id} has been successfully cancelled, and a confirmation email has been sent to you."

    if status == "shipped":
        send_email(customer_id=requester, template="general_reply", order_id=order_id)
        return f"Order {order_id} has already shipped and cannot be cancelled. You can request a refund after delivery."

    if status == "delivered":
        customer = get_customer(customer_id=requester)
        tier = customer["tier"]
        days = order["days_since_delivery"]
        limit = 60 if tier == "gold" else 30

        if days > limit:
            return f"Order {order_id} has already been delivered, so it cannot be cancelled. Since you are a {tier} customer and it has been {days} days since delivery, it is also outside the {limit}-day refund window."
        else:
            return f"Order {order_id} has already been delivered and cannot be cancelled. You can request a refund if needed."

    if status == "cancelled":
        return f"Order {order_id} has already been cancelled."

    return f"Order {order_id} is in {status} status and cannot be cancelled."
