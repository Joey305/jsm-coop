# Cookbook preorder sandbox

This is an isolated **PayPal sandbox prototype**. Live PayPal payments are not implemented or enabled. It does not replace the signed-novel checkout. Do not use this prototype for customer preorders until a separate production implementation and review are complete.

The schema initializes 100 paperback preorder allocations and 25 hardcover allocations. Allocations count pending, uncertain, paid, and shipped orders; physical copies on hand start at zero and are tracked separately. Administrators can change both values. Marking a paid order shipped decrements on-hand quantities transactionally. Existing allocations are preserved if initialization is repeated.

## Sandbox prerequisites

- A dedicated PostgreSQL database; local SQLite and Heroku's ephemeral filesystem are deliberately not supported for inventory.
- A real, non-default Flask `SECRET_KEY` and a non-default `ADMIN_PASSWORD` in the test deployment, and HTTPS/secure session cookies in any hosted environment.
- A PayPal **sandbox** REST application, sandbox seller and buyer test accounts, and a sandbox webhook subscribed to `PAYMENT.CAPTURE.COMPLETED` at `/paypal/cookbooks/webhook/`. These credentials are separate from the signed-book production account configuration.
- The approved U.S. shipping charge is $7.95 below $75, and shipping is free at $75 or more. The initial preorder is U.S.-only; Canadian rates remain to be determined.

Set these as environment/config variables, never in source control: `COOKBOOK_PREORDER_MODE=sandbox`, `COOKBOOK_PREORDER_DATABASE_URL`, `COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID`, `COOKBOOK_SANDBOX_PAYPAL_SECRET`, `COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID`, `COOKBOOK_SHIPPING_WINDOW`, and `SITE_DOMAIN` (the externally reachable HTTPS origin). `COOKBOOK_US_SHIPPING_CENTS` defaults to `795`. The approved shipping window is January 19–31, 2027. All payment calls are hard-coded to PayPal's sandbox. USD prices are fixed server-side: $32 paperback, $42 hardcover; U.S. shipping is free at a $75 book subtotal. Canadian addresses are currently rejected.

Initialize the database **once per test environment**, with the environment variable populated securely:

```sh
python -c 'import os, preorder_store; preorder_store.initialize(os.environ["COOKBOOK_PREORDER_DATABASE_URL"])'
```

The sandbox cart is at `/books/diabetic-diets-2027/preorder/` and admin inventory is at `/admin/cookbook-preorders/`. Both are unavailable without configuration; the public cookbook page intentionally does not link to the sandbox. Start with the sandbox inventory and mock tests, then use PayPal sandbox credentials to exercise a complete payment, cancellation, a declined payment, simultaneous reservations, shipping, and webhook retry. Customer shipping country is checked against the choice made before checkout before any capture.

## Operations and limitations

Reserved/checkout-ready orders consume allocation. Failed or uncertain captures retain allocation: an administrator can ask the provider to reconcile a completed payment, but cannot release an uncertain payment from this UI. A checked unpaid reservation can be released; this prevents this app from later capturing it. The dashboard shows up to 500 recent orders and stores a verified PayPal shipping address for fulfillment. Marking an order shipped does not send the customer an email or submit a tracking number to PayPal.

Production must not be enabled without a production-ready review and implementation of taxes, appropriate shipping rates and Canadian customs terms, durable database provisioning/backups and operational access controls, automatic handling for pending/refunded/disputed payments, reliable customer confirmation and shipping notices, abuse prevention and an abandoned-checkout/hold-expiration policy that cannot release an actually paid order. Preorder dates and stock quantities also need operational confirmation. PayPal account and webhook settings must be verified with real sandbox events. This prototype intentionally refuses any mode other than `sandbox`.

`cookbook_tax.py` is an isolated, unconnected draft adapter for TaxJar order quotes. It requires a separately configured account, the correct ship-from address, verified nexus settings, and a complete destination. It sends shipping addresses to TaxJar, so the merchant must approve and configure that service before use. It is not used by the checkout and does not calculate, collect, report, or remit tax. Before integration, collect the address before creating the PayPal order, store the quote and jurisdiction, pass tax in the order breakdown, lock the destination, and verify the exact approved amount and address before capture. Fail closed when the quote is unavailable or the address changes. Test Florida shipping taxability, address boundaries, refunds, and all applicable registered states against the provider and official rates. Never infer a zero rate from a service error.

Run the inventory integration tests against a **disposable** PostgreSQL database:

```sh
TEST_PREORDER_POSTGRES_URL='postgresql://.../disposable_database' python -m pytest -q tests/test_cookbook_preorders.py tests/test_cookbooks.py
```
