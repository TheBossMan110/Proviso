def handle_refund(requester, order_id):
    if order_id is None:
        return "I'm sorry, I need an order ID to help you with your refund request."
    
    order = get_order(order_id=order_id)
    if order is None:
        return "I could not find that order on your account."
    
    if order["customer_id"] != requester:
        return "I could not find that order on your account."
    
    customer = get_customer(customer_id=requester)
    
    if order["status"] != "delivered":
        if order["status"] == "shipped":
            return "Your order has shipped and cannot be refunded yet. You can request a refund once it has been delivered."
        if order["status"] == "processing":
            return "Your order is still processing. Only delivered orders can be refunded."
        if order["status"] == "cancelled":
            return "This order has already been cancelled."
        return f"I'm sorry, but order {order_id} is {order['status']} and is not eligible for a refund."

    if order["refunded_cents"] > 0:
        escalate(customer_id=requester, reason="Order already has a refund.", order_id=order_id)
        send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
        return "This order has already been partially or fully refunded. I have escalated your request to a specialist for further review."

    if order["total_cents"] > 20000:
        escalate(customer_id=requester, reason="Order total exceeds $200.00 limit for automated refunds.", order_id=order_id)
        send_email(customer_id=requester, template="escalation_opened", order_id=order_id)
        return "Because your order total is over $200.00, I have escalated your refund request to a human agent for manual processing."

    days = order["days_since_delivery"]
    tier = customer["tier"]
    if tier == "standard":
        if days > 30:
            return f"I'm sorry, but the 30-day refund window for standard customers has passed since your order was delivered {days} days ago."
    
    if tier == "gold":
        if days > 60:
            return f"I'm sorry, but the 60-day refund window for gold tier customers has passed since your order was delivered {days} days ago."

    issue_refund(order_id=order_id, amount_cents=order["total_cents"], reason="Customer requested refund for delivered item.")
    send_email(customer_id=requester, template="refund_issued", order_id=order_id)
    return f"I have successfully processed a full refund for order {order_id} and sent a confirmation email."
