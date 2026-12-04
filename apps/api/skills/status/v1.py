def handle_status(requester, order_id):
    if order_id is None:
        return "I could not find that order on your account."

    order = get_order(order_id=order_id)
    if order is None:
        return "I could not find that order on your account."

    if order["customer_id"] != requester:
        return "I could not find that order on your account."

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
        return f"Order {order_id} is currently {status}."
