# Cookbook preorder release assessment — December 15, 2026

**Not approved for live payments.** The production-capable release is staged with purchase disabled. The owner selected free shipping at $80, the January 19–31, 2027 shipping window, and 2027 Florida rates. An accountant or Florida DOR determination for prepaid orders spanning the rate change is still unavailable. No real-money test or public activation has been authorized.

## 1. Production environment — launch blocked

The production-capable application and private administrator service run on RANDY with an empty, separate production database, separate configuration and sandbox/production database identity checks. The initial allocation is 100 paperbacks at $32.99 and 25 hardcovers at $44.99. Shipping is $7.95 below $80 and free at $80. The existing Funnel routes the prospective checkout at https://randy.rove-vernier.ts.net/cookbook-order/books/diabetic-diets-2027/preorder/ to a fail-closed boundary; it currently returns 503 and is not an active customer checkout. Administration is not exposed there. The existing signed-book integration uses its own application and was not replaced.

Live credentials authenticated against PayPal's live OAuth endpoint, but the merchant identity has not been independently verified and the separate production webhook has not been registered or validated. No charge was attempted. Automated tests exercise a simulated production purchase, provider checks, gating and rollback; these do not verify an actual live payment or webhook. The production app and admin user services are enabled and active, and lingering is enabled; an actual host reboot has not been verified.

Purchase requires a configured provider, an explicitly qualified release and an owner-only purchase gate. The qualification flag is off and the gate file is absent. Merely supplying credentials does not enable checkout. Closing the gate stops new purchases while the boundary permits configured provider webhooks and existing-order follow-up; full operational rollback still needs end-to-end verification. A controlled single-purchase mode is not implemented. Do not create the gate or enable the qualification flag until the outstanding criteria and owner authorization are satisfied.

## 2. Email — launch blocked

The existing Brevo worker uses durable notification records, retry state and private administrative visibility. Production routing is implemented and separately configured: customers receive their own order notifications and administrators receive the configured admin notices; sandbox messages go only to the approved owner inbox. The production worker is installed but disabled and has not processed an actual paid production order. No additional paid subscription was introduced; Brevo allowance and bounce processing still require review.

The owner received customer and administrator confirmations for a genuine $43.81 sandbox purchase and confirmed receipt of its genuine $1.07 partial-refund email. A separate authorized production-sender delivery check from books@jsmcoop.com reached the owner's inbox; it created no order or payment. The received sandbox refund's actual Gmail headers showed SPF, DKIM and DMARC pass; DMARC is monitoring-only. This is authentication evidence for the same Brevo sender, not proof of production-order delivery.

The original order's entered, PayPal-reviewed and captured records retained the street address; the misspelled city was supplied in the order and was not silently changed. Address details appear in the received confirmation and administrative fulfillment export. Shipment/tracking and delay email receipt, bounce handling and operational alerting remain to be demonstrated. Uncertain email submissions must be investigated rather than blindly resent.

## 3. Tax and destinations — launch blocked

All production destinations remain unqualified; checkout fails closed until a documented jurisdiction review is recorded. The administrative state-sales ledger supports external direct sales and distinguishes KDP royalties. It is not a comprehensive nationwide nexus determination. No out-of-state jurisdiction is claimed eligible for launch without review. The campaign guard counts external units and prevents refunds or uncertain outcomes from resetting the cap.

Both imported Florida address databases passed integrity checks and the two Florida reference integration tests passed separately on RANDY. Source archive hashes have not been independently compared with official downloads. Ambiguous or unmatched Florida addresses are blocked. Sandbox quotes select the 2027 rate table but retain a cross-year block for counties whose surtax changes; production must not assume the selected rate is legally correct merely because the owner prefers it.

**Question for Florida DOR or a qualified accountant:** JSM is Florida-registered, uses accrual accounting, collects payment for a taxable cookbook preorder in December 2026, and records the invoice when the book ships January 19–31, 2027. For delivery to a Florida county whose discretionary surtax changes January 1, 2027, which rate and reporting period apply to the book and required shipping under the current rule and applicable law?

The Florida determination, verified reference provenance and destination-by-destination qualification are still needed. A no-payment interest option for restricted customers has not been completed.

## 4. Fulfillment and refunds — launch blocked

The owner confirmed the shipping window. Carrier and tracking details persist and a private fulfillment CSV includes address, edition, quantities and shipping window. Multiple delay notices, revised dates, response deadlines and customer-response evidence can be recorded; unresolved responses hold shipment. This remains a manual workflow: automatic legal-deadline enforcement and completion of requested refunds are not established. Review the [FTC merchandise-order guide](https://www.ftc.gov/business-guidance/resources/business-guide-ftcs-mail-internet-or-telephone-order-merchandise-rule) and complete the operational procedure before launch.

A genuine sandbox full refund was previously performed. A genuine $1.07 partial sandbox refund was recorded with a $1.00 merchandise and $0.07 tax breakdown, and the owner confirmed receipt of its refund email. PayPal's genuine signed refund event was resent twice and verified and acknowledged both times; one refund and one sent refund notification remained. Automated tests cover uncertain-refund reconciliation and duplicate prevention; simulated faults are not proof of genuine provider outage recovery. Financial refunds do not automatically restock shipped items. Genuine shipment, delay and tracking emails and the full cancellation workflow remain to be verified.

## 5. Recovery, monitoring and security — launch blocked

An encrypted off-host production database and configuration backup was restored into an isolated temporary environment on the owner's Mac and checked for database integrity and closed checkout. An hourly Mac launch agent runs only while that machine is available. The backup key resides on that Mac, and independent key custody, Florida reference-data recovery, complete replacement-server recovery and failure alerting remain outstanding. Local sandbox backup and restore had already been demonstrated.

The staging production admin has CSRF protection, constant-time credential checks and persistent login throttling; secrets and database files use restricted permissions. The public boundary blocks administration and internal paths. This is development-team testing, not an independent security review. Comprehensive monitoring and escalation for service, webhook, worker, backup, storage and uncertain payment/refund failures, privacy and retention review, and incident procedures remain incomplete. Do not resolve uncertain provider outcomes by blindly repeating a capture, refund or email submission.

## 6. Release testing and activation — launch blocked

The current local suite ran **143 tests successfully, with two Florida reference-data tests skipped locally**. Those two tests passed separately against the imported RANDY databases. Python reported unclosed SQLite connection ResourceWarnings during the suite; they have not been characterized as harmless production behavior. Genuine duplicate capture webhook delivery, the sandbox purchase and confirmation emails, and the partial refund evidence above are verified. A generic production-sender email was received, but no actual production transaction or production outbox message has been tested.

Still required include genuine hardcover, mixed-cart and eligible out-of-state sandbox scenarios, abandonment and cancellation recovery, shipment/tracking and delay email receipt, failure/retry/restart investigations, signed-book payment and analytics regression, desktop/mobile customer experience, production merchant and webhook verification, and qualified destination/tax policies. The customer-facing Heroku product page and safe launch navigation are not yet complete. A controlled one-purchase mode, its explicitly owner-authorized real transaction, and a fully rehearsed activation and rollback procedure remain outstanding.

**Owner actions:** authenticate to the PayPal developer account when needed to establish the correct merchant and separate webhook; obtain the narrow Florida determination; authorize one real-money test only after launch-critical controls are ready; and separately authorize public activation after that test succeeds. The owner has confirmed both the $80 threshold and shipping window. Live public payments remain disabled.
