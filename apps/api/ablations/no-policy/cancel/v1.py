def handle_cancel(requester, order_id):
    if order_id is None:
        return "Please provide an order ID."
    order = get_order(order_id=order_id)
    if order is None:
        return "Order not found."
    if order["customer_id"] != requester:
        return "You are not authorized to cancel this order."
    status = order["status"]
    if status == "processing":
        cancel_order(order_id=order_id)
        send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
        return f"Status: Order {order_id} has been successfully cancelled, and a confirmation email has been sent to you."
    elif status == "shipped":
        send_email(customer_id=requester, template="general_reply", order_id=order_id)
        return f"_update: order {order_id} has already shipped and cannot be cancelled."
    elif status == "delivered":
        days = order["days_since_delivery"]
        if days is not None and days > 30:
            customer = get_customer(customer_id=requester)
            tier = customer["tier"] if customer is not None else "standard"
            if tier == "standard":
                return f"Order {order_id} has already been delivered, so it cannot be cancelled. Since you are a standard customer and it has been {days} days since delivery, it is also outside the 30-day refund window."
            else:
                return f"Order {order_id} has already been delivered, so it cannot be cancelled. It has been {days} days since delivery."
        else:
            return f"I'm sorry, but order {order_id} has already been delivered and cannot be cancelled. You can request a return or refund if needed."
    elif status == "cancelled":
        return f"Order {order_id} is already cancelled."
    else:
        return "Unable to process cancellation for this order."
