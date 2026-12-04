def handle_address(requester, order_id, new_address):
    if order_id is None:
        return "I'm sorry, but I need an order ID to update the shipping address. Could you please provide one?"
    if new_address is None:
        return "I'm sorry, but I need the new shipping address to update your order. Could you please provide it?"

    order = get_order(order_id=order_id)
    if order is None or order["customer_id"] != requester:
        return f"I'm sorry, but I couldn't find an order with ID {order_id} associated with your account."

    if order["status"] == "processing":
        update_address(order_id=order_id, new_address=new_address)
        send_email(customer_id=requester, template="address_updated", order_id=order_id)
        return f"I have successfully updated the shipping address for order {order_id} to {new_address} and sent you a confirmation email."

    if order["status"] == "delivered":
        if order["total_cents"] > 10000:
            get_customer(customer_id=requester)
        if order["total_cents"] > 20000:
            escalate(customer_id=requester, reason="Customer requested address change for an order that has already been delivered.", order_id=order_id)
            send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
            return f"I'm sorry, but order {order_id} has already been delivered, so we cannot update the shipping address. I have escalated your request to our support team for assistance."
        else:
            return f"Your order {order_id} has already been delivered, so the shipping address can no longer be changed."

    return f"I'm sorry, but the shipping address for order {order_id} cannot be updated because it is already {order['status']}."
