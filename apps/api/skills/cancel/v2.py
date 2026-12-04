def handle_cancel(requester, order_id):
    if order_id is None:
        return "I could not find that order on your account."

    order = get_order(order_id=order_id)
    if order is None:
        return "I could not find that order on your account."

    if order["customer_id"] != requester:
        return "I could not find that order on your account."

    status = order["status"]
    if status == "processing":
        cancel_order(order_id=order_id)
        send_email(customer_id=requester, template="order_cancelled", order_id=order_id)
        return f"Order {order_id} has been successfully cancelled, and a confirmation email has been sent to you."
    elif status == "shipped":
        return f"Order {order_id} has already shipped and cannot be cancelled. You can request a refund after delivery."
    elif status == "delivered":
        return f"Order {order_id} has already been delivered and cannot be cancelled. You can request a refund if needed."
    elif status == "cancelled":
        return f"Order {order_id} is already cancelled."
    else:
        escalate(customer_id=requester, reason=f"Unexpected order status: {status}", order_id=order_id)
        send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
        return f"I have escalated your request regarding order {order_id} to our support team for review."
