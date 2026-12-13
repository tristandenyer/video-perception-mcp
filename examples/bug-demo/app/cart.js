// Checkout totals for the demo shop. Contains one deliberate bug for the bug-demo example.

const UNIT_PRICE = 18.0;

function money(n) {
  return "$" + Number(n).toFixed(2);
}

function shippingCost() {
  const option = document.getElementById("shipping").selectedOptions[0];
  if (option.dataset.free === "true") return 0;
  return option.value;
}

function orderTotals(qty) {
  const subtotal = qty * UNIT_PRICE;
  const shipping = shippingCost();
  return { subtotal, shipping, total: subtotal + shipping };
}

function render() {
  const qty = Math.max(1, parseInt(document.getElementById("qty").value, 10) || 1);
  const t = orderTotals(qty);
  document.getElementById("subtotal").textContent = money(t.subtotal);
  document.getElementById("shipcost").textContent = money(t.shipping);
  document.getElementById("total").textContent = money(t.total);
}

document.getElementById("qty").addEventListener("input", render);
document.getElementById("shipping").addEventListener("change", render);
render();
