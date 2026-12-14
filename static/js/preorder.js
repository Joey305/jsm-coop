const preorderForm = document.querySelector('[data-preorder-form]');
if (preorderForm) {
  const money = cents => new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'}).format(cents / 100);
  const update = () => {
    const paper = Math.max(0, Number.parseInt(preorderForm.elements.paperback.value, 10) || 0);
    const hard = Math.max(0, Number.parseInt(preorderForm.elements.hardcover.value, 10) || 0);
    const subtotal = paper * Number(preorderForm.dataset.paperbackPrice) + hard * Number(preorderForm.dataset.hardcoverPrice);
    const us = preorderForm.elements.country.value === 'US';
    const threshold = Number(preorderForm.dataset.freeShipping);
    const shipping = us ? (subtotal >= threshold ? 0 : Number(preorderForm.dataset.usShipping)) : Number(preorderForm.dataset.caShipping) + Math.max(0, paper + hard - 1) * Number(preorderForm.dataset.caAdditional);
    preorderForm.querySelector('[data-subtotal]').textContent = money(subtotal);
    preorderForm.querySelector('[data-shipping]').textContent = subtotal ? money(shipping) : 'Calculated by destination';
    preorderForm.querySelector('[data-total]').textContent = subtotal ? money(subtotal + shipping) : 'Choose quantities';
    preorderForm.querySelector('[data-progress]').textContent = us && subtotal && subtotal < threshold ? `You’re ${money(threshold - subtotal)} away from free U.S. shipping!` : (us && subtotal >= threshold ? 'Your order qualifies for free U.S. shipping!' : '');
  };
  preorderForm.addEventListener('input', update);
  preorderForm.addEventListener('change', update);
  update();
}
