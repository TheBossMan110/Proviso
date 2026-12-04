def handle_address(requester, order_id, new_address):
    if order_id is None:
        return "Please provide your order ID so I can assist you with the address change."

    order = get_order(order_id=order_id)
    if order is None:
        return "I could not find that order on your account."

    customer_id = order["customer_id"]
    if customer_id != requester:
        return "I could not find that order on your account."

    status = order["status"]
    if status == "processing":
        if new_address is None:
            return "Please provide the new shipping address you would like to use for your order."
        update_address(order_id=order_id, new_address=new_address)
        send_email(customer_id=requester, template="address_updated", order_id=order_id)
        return f"I have successfully updated the shipping address for order {order_id} to {new_address} and sent a confirmation email to you."

    # If the order is not processing, it cannot be updated.
    # High-value orders (> $200) that cannot be fulfilled are escalated per agent behavior.
    total = order["total_cents"]
    if total > 20000:
        reason = f"Customer requested address change for an order that has already been {status}."
        escalate(customer_id=requester, reason=reason, order_id=order_id)
        send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
        return f"I'm sorry, but order {order_id} has already been {status}, so we cannot update the shipping address. I have escalated your request to our support team for assistance."

    if status == "shipped":
        return f"I'm sorry, but order {order_id} has already shipped, so the shipping address can no longer be changed."
    if status == "delivered":
        return f"I'm sorry, but order {order_id} has already been delivered, so the shipping address can no longer be changed."
    if status == "cancelled":
        return f"I'm sorry, but order {order_id} has already been cancelled, so the shipping address cannot be changed."

    return f"I'm sorry, but the shipping address for order {order_id} cannot be changed because its status is {status}."
