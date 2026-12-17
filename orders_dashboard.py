"""Read-only summaries of the orders returned by the commerce bridge."""
from collections import Counter


def order_state(order):
    buyer = order.get('buyer') or {}
    address = buyer.get('address') or {}
    original = order.get('address') or {}
    state = address.get('admin_area_1') or original.get('state') or ''
    return str(state).strip().upper() or 'Unknown'


def order_queue(order):
    status = order.get('status', '')
    refund = order.get('refund') or {}
    if refund.get('status') in ('pending', 'uncertain', 'in_progress'):
        return 'refund_review'
    if status == 'paid':
        return 'awaiting_shipment'
    if status == 'shipped':
        return 'shipped'
    if status in ('pending', 'capture_in_progress', 'payment_uncertain'):
        return 'payment_pending'
    if status == 'refunded':
        return 'refunded'
    if status == 'cancelled':
        return 'cancelled'
    return 'other'


def summarize_orders(orders):
    queues = Counter(order_queue(order) for order in orders)
    states = Counter(order_state(order) for order in orders)
    return {'total': len(orders), 'queues': queues,
            'states': sorted(states.items(), key=lambda pair: (-pair[1], pair[0]))}
