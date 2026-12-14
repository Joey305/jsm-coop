> **SQLite migration checkpoint:** The active sandbox checkout now uses `JSM_COMMERCE_DB_PATH`, an absolute path to a separate SQLite file. The PostgreSQL instructions below describe the previous implementation and must not be used. Initialize a disposable local file with `python -c 'import preorder_store; preorder_store.initialize("/absolute/path/to/jsm_commerce.sqlite3")'`. The checkout remains sandbox-only and computes a pre-tax test total. Existing PostgreSQL data is not migrated.

# Cookbook preorder sandbox

This is an isolated **PayPal sandbox prototype**. Live PayPal payments are not implemented or enabled. It does not replace the signed-novel checkout. Do not use this prototype for customer preorders until a separate production implementation and review are complete.

The schema initializes 100 paperback preorder allocations and 25 hardcover allocations. Allocations count pending, uncertain, paid, and shipped orders; physical copies on hand start at zero and are tracked separately. Administrators can change both values. Marking a paid order shipped decrements on-hand quantities transactionally. Existing allocations are preserved if initialization is repeated.

## Sandbox prerequisites

- A dedicated PostgreSQL database; local SQLite and Heroku's ephemeral filesystem are deliberately not supported for inventory.
- A real, non-default Flask `SECRET_KEY` and a non-default `ADMIN_PASSWORD` in the test deployment, and HTTPS/secure session cookies in any hosted environment.
- A PayPal **sandbox** REST application, sandbox seller and buyer test accounts, and a sandbox webhook subscribed to `PAYMENT.CAPTURE.COMPLETED` at `/paypal/cookbooks/webhook/`. These credentials are separate from the signed-book production account configuration.
- The approved U.S. shipping charge is $7.95 below $75, and shipping is free at $75 or more. The initial preorder is U.S.-only; Canadian rates remain to be determined.

Set these as environment/config variables, never in source control: `COOKBOOK_PREORDER_MODE=sandbox`, `COOKBOOK_PREORDER_DATABASE_URL`, `COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID`, `COOKBOOK_SANDBOX_PAYPAL_SECRET`, `COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID`, `COOKBOOK_SHIPPING_WINDOW`, and `SITE_DOMAIN` (the externally reachable HTTPS origin). `COOKBOOK_US_SHIPPING_CENTS` defaults to `795`. The approved shipping window is January 19–31, 2027. All payment calls are hard-coded to PayPal's sandbox. USD prices are fixed server-side: $32.99 paperback, $44.99 hardcover; U.S. shipping is free at a $75 book subtotal. Canadian addresses are currently rejected.

Initialize the database **once per test environment**, with the environment variable populated securely:

```sh
python -c 'import os, preorder_store; preorder_store.initialize(os.environ["COOKBOOK_PREORDER_DATABASE_URL"])'
```

The sandbox cart is at `/books/diabetic-diets-2027/preorder/` and admin inventory is at `/admin/cookbook-preorders/`. Both are unavailable without configuration; the public cookbook page intentionally does not link to the sandbox. Start with the sandbox inventory and mock tests, then use PayPal sandbox credentials to exercise a complete payment, cancellation, a declined payment, simultaneous reservations, shipping, and webhook retry. Customer shipping country is checked against the choice made before checkout before any capture.

The sandbox review fetches the approved PayPal order and displays its shipping address and test total. Capture requires a matching fresh provider response; a changed or incomplete address blocks capture. This review is not address validation and does not calculate tax. Run `initialize` again when upgrading an existing sandbox database to add the review snapshot column; inventory allocations are preserved. Previously issued sandbox orders need to visit the review page before capture.

## Outstanding owner and deployment decisions

- Owner reported on December 13, 2026 that JSM's business activity and registration are only in Florida and it has made no sales. Confirm the scope of those facts and reassess as activity or sales change; this is not a verified nationwide nexus determination.
- Provide a dedicated disposable database and sandbox seller, buyer, API and webhook configuration for end-to-end testing. Never place credentials in the repository or chat.
- Obtain and verify a reliable Florida DOR address/jurisdiction dataset, its licensing and update process. The DOR Pointmatch endpoint failed TLS certificate verification in the development environment on December 13, 2026; do not bypass certificate checks. The Census experiment is not authoritative enough on its own to activate tax collection.
- Install and independently verify effective Florida rates and tax timing, including changes in the [2027 DOR surtax publication](https://floridarevenue.com/Forms_library/current/dr15dss_27.pdf). Required shipping is part of the taxable price under the conditions described in [DOR's delivery guidance](https://floridarevenue.com/faq/Pages/FAQDetails.aspx?FAQID=1277); confirm the actual checkout terms and tax treatment before activation.
- Complete address collection before order creation, locked tax quotes, refunds, durable notifications, abandoned reservation reconciliation, dispute handling, backups and access controls. Confirm PayPal's applicable preorder policies and implement the [FTC shipment-delay and refund requirements](https://www.ftc.gov/legal-library/browse/rules/mail-internet-or-telephone-order-merchandise-rule). The review snapshot does not complete these requirements.

## Operations and limitations

Reserved/checkout-ready orders consume allocation. Failed or uncertain captures retain allocation: an administrator can ask the provider to reconcile a completed payment, but cannot release an uncertain payment from this UI. A checked unpaid reservation can be released; this prevents this app from later capturing it. The dashboard shows up to 500 recent orders and stores a verified PayPal shipping address for fulfillment. Marking an order shipped does not send the customer an email or submit a tracking number to PayPal.

Production must not be enabled without a production-ready review and implementation of taxes, appropriate shipping rates and Canadian customs terms, durable database provisioning/backups and operational access controls, automatic handling for pending/refunded/disputed payments, reliable customer confirmation and shipping notices, abuse prevention and an abandoned-checkout/hold-expiration policy that cannot release an actually paid order. Preorder dates and stock quantities also need operational confirmation. PayPal account and webhook settings must be verified with real sandbox events. This prototype intentionally refuses any mode other than `sandbox`.

`florida_tax.py` contains an isolated, unconnected tax arithmetic draft. It does not look up an address and is not used by checkout. Florida's address/jurisdiction dataset and effective county surtax rates must be loaded and verified before it can be used; access to the official download endpoint failed certificate verification during development. Before integration, collect the address before creating the PayPal order, store the quote and jurisdiction, pass tax in the order breakdown, lock the destination, and verify the exact approved amount and address before capture. Fail closed when the quote is unavailable or the address changes. Test Florida shipping taxability, address boundaries, refunds, and all applicable registered states against official rates. Never infer a zero rate from a lookup error.

`florida_geocoder.py` is an experimental alternative using the free U.S. Census Geocoder. Its address-range coordinates are interpolated, not Florida DOR jurisdiction determinations; forwarded-export addresses and boundary cases require special handling. It is not wired to checkout. Enabling it would transmit the customer's street address to the Census Bureau. Independently verify its accuracy against DOR address data, specify privacy handling and a no-match workflow, install and maintain effective DOR rates, and confirm the applicable tax timing before integrating. ZIP codes alone can cross county lines and must not decide a rate.

Run the inventory integration tests against a **disposable** PostgreSQL database:

```sh
TEST_PREORDER_POSTGRES_URL='postgresql://.../disposable_database' python -m pytest -q tests/test_cookbook_preorders.py tests/test_cookbooks.py
```
