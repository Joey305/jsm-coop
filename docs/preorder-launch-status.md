# Cookbook launch status — December 14, 2026

**Not ready for customer payments.** The current implementation accepts sandbox mode only. No genuine sandbox transaction, confirmation email, public sandbox deployment, or production activation has been verified. Preserve the signed-book payment integration and analytics receiver.

## Deployment findings

The existing website is deployed on Heroku; RANDY is reachable as `ssh randy` and has persistent disk. RANDY's public Tailscale Funnel at `https://randy.rove-vernier.ts.net` proxies an existing service on port 8787. Do not replace that route or service. The website checkout currently talks to its local SQLite file, not the RANDY commerce API. Heroku's local filesystem is not a persistent authoritative database. The isolated RANDY inventory experiment is not connected to checkout. A safe deployment needs either the whole checkout on RANDY behind an independently routed HTTPS origin or a completed authenticated commerce API; neither is verified yet.

## Owner setup for genuine sandbox testing

1. In the [PayPal Developer Dashboard](https://developer.paypal.com/dashboard/), create or select a **sandbox business seller** and a separate **sandbox personal buyer**. Create a sandbox REST app associated with that seller. Keep the seller account identity available for merchant verification.
2. A public HTTPS sandbox origin must first be routed to the isolated checkout without changing RANDY's existing service. In that sandbox app, add `<SANDBOX_HTTPS_ORIGIN>/paypal/cookbooks/webhook/` and subscribe to `PAYMENT.CAPTURE.COMPLETED`. Save its webhook ID. The exact origin is not yet provisioned; do not substitute the existing signed-book `/paypal/webhook` listener.
3. Put secrets in a host-only, owner-readable environment file outside the repository, with mode `0600`. Configure `COOKBOOK_PREORDER_MODE=sandbox`, `JSM_COMMERCE_DB_PATH` (absolute persistent path), `COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID`, `COOKBOOK_SANDBOX_PAYPAL_SECRET`, `COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID`, `COOKBOOK_US_SHIPPING_CENTS=795`, `COOKBOOK_SHIPPING_WINDOW=January 19–31, 2027`, `SITE_DOMAIN` (the sandbox HTTPS origin), `SECRET_KEY`, `SESSION_COOKIE_SECURE=1`, and both `FLORIDA_ADDRESS_REFERENCE_DB_PATH` and `FLORIDA_ADDRESS_REFERENCE_2026_DB_PATH`. Do not send credentials in chat or commit them. Production signed-book credentials are separate.
4. Provision and verify a real email delivery transport. The current notification outbox has only a simulated transport; the public contact address alone does not send mail.
5. Once configured, test the requested purchase, cancellation, duplicate, webhook, refund, uncertain-outcome, email, restart, and administration scenarios. Confirm the seller account received the sandbox funds. None have been completed yet.

## Tax and fulfillment investigation

Florida's [transition rule](https://floridarevenue.com/rules/pdf/12A-15_finaltext_eff_061422.pdf) considers invoice recording and customary delivery periods; 45 days is an audit consideration, not a blanket authorization. Whether December preorder payment/invoicing and January delivery satisfy the rule is unresolved. Broward, Gadsden, Gilchrist, and Gulf have different 2026 and 2027 county surtax rates. The current sandbox blocks those counties in 2026; whether additional timing or tax treatment is affected still needs a Florida DOR or qualified tax determination. Dataset files are imported but their recorded provenance says user-supplied and not independently authenticated. Do not relax the safeguards on that basis.

The zero-tax assumption for every non-Florida state is not a verified national policy. For example, [California](https://cdtfa.ca.gov/industry/out-of-state-retailers/registration.htm) and [New York](https://www.tax.ny.gov/pubs_and_bulls/publications/sales/nexus.htm) describe different thresholds and lookback periods. Initial no-sales and Florida-only facts help, but all relevant state rules and all JSM channels must be considered, and enforceable cumulative controls and state reports are not implemented. Refunds and cancellations must not reset safety-limit accounting. Do not enable live payments based on sandbox estimates.

The [FTC rule](https://www.ftc.gov/business-guidance/resources/business-guide-ftcs-mail-internet-or-telephone-order-merchandise-rule) requires a reasonable basis for the advertised shipping date and a delay/cancellation/refund process. The repository does not establish a production or fulfillment basis for January 19–31. Document that basis before offering the promise. If delay is expected, give timely notice and obtain the required consent or promptly refund; if shipment will not occur, cancel and refund.

## Launch-critical work still outstanding

Complete the connected deployment, durable backups and restore checks, production security review, merchant validation, conservative cumulative sales controls and cross-channel accounting, tax verification or narrowly restricted destinations with no-payment interest capture, operational email, payment reconciliation and manual partial-refund procedure. Verify an end-to-end real sandbox lifecycle and signed-book/analytics regression on the actual architecture. Only then prepare a single live activation procedure for owner approval. Live payments remain disabled.

## Post-launch backlog

Nationwide automated nexus engine; advanced finance and inventory dashboards; complex tax classifications; automated partial refunds; digital products; wholesale; international shipping; additional marketing; comprehensive manual address verification; unrelated administrative modules.
