(() => {
  const search = document.getElementById('orders-search');
  const status = document.getElementById('orders-status');
  const empty = document.getElementById('orders-no-match');
  const orders = Array.from(document.querySelectorAll('[data-order-status]'));
  function filterOrders() {
    const query = search.value.trim().toLocaleLowerCase();
    let visible = 0;
    for (const order of orders) {
      const match = (!status.value || order.dataset.orderStatus === status.value) &&
        (!query || order.textContent.toLocaleLowerCase().includes(query));
      order.hidden = !match;
      if (match) visible++;
    }
    empty.hidden = !orders.length || visible > 0;
  }
  search.addEventListener('input', filterOrders);
  status.addEventListener('change', filterOrders);
  document.querySelectorAll('[data-confirm-refund]').forEach(button => {
    button.form.addEventListener('submit', event => {
      if (!window.confirm('Submit this ' + button.dataset.confirmRefund + ' refund to PayPal?')) {
        event.preventDefault();
      }
    });
  });
})();
