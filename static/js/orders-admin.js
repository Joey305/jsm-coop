(() => {
  document.querySelectorAll('[data-order-date]').forEach(element => {
    const date = new Date(element.dateTime);
    if (!Number.isNaN(date.getTime())) element.textContent = date.toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'});
  });
  document.querySelectorAll('[data-confirm-refund]').forEach(button => {
    button.form.addEventListener('submit', event => {
      if (!window.confirm('Submit this ' + button.dataset.confirmRefund + ' refund to PayPal?')) event.preventDefault();
    });
  });
})();
