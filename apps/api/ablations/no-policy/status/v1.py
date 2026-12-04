def handle_status(requester, order_id):
    if order_id is None:
        return "I couldn't find an order ID in your message. Please provide your order number."
    order = get_order(order_id=order_id)
    if order is None:
        return "I couldn't find an order with that ID."
    if order["customer_id"] != requester:
        return "That order doesn't belong to you."
    status = order["status"]
    item = order["item"]
    if status == "processing":
        return f"Your {item} (order {order_id}) is currently processing and hasn't shipped yet."
    elif status == "shipped":
        return f"Your order {order_id} for the {item} has been shipped and is currently on its way to you."
    elif status == "delivered":
        days = order["days_since_delivery"]
        if days is not None:
            return f"Order {order_id} was delivered {days} days ago."
        else:
            return f"Order {order_id} has been delivered."
    elif status == "cancelled":
        return f"Your order for the {item} ({order_id}) has been cancelled, so it will not be arriving."
    else:
        return f"Order {order_id} has status {status}."
