# PayPal sandbox setup for the existing cookbook prototype

These steps prepare **test accounts only**. The unified RANDY commerce service
and its eventual webhook URL do not yet exist. The current cookbook sandbox is
not ready for customer orders and does not calculate tax.

1. Sign in to the [PayPal Developer Dashboard](https://developer.paypal.com/dashboard/) with the business owner account. Select **Sandbox**, not Live.
2. Open **Testing Tools → Sandbox Accounts**. PayPal normally provides a
   business seller and personal buyer. Create dedicated U.S. test accounts if
   desired, and use **View/Edit Account** to find their sandbox login details.
   These are simulated accounts; do not use real customer data.
3. Under **Apps & Credentials**, create a sandbox REST app of type **Merchant**
   associated with the sandbox business account. Open it to find its client ID
   and secret. Keep the secret in the deployment's secret configuration; do not
   paste it into chat, commit it, or reuse the live signed-book credentials.
4. Once an isolated, externally reachable HTTPS sandbox deployment exists,
   open that app's **Sandbox Webhooks → Add Webhook**. The current prototype
   listens at `/paypal/cookbooks/webhook/` and handles
   `PAYMENT.CAPTURE.COMPLETED`; configure the full sandbox origin plus this
   path, subscribe to that event, and save the resulting webhook ID. The future
   unified service may need different events and a different endpoint. Merely
   subscribing to refund or dispute events does not make the current prototype
   handle them.
5. Place the values in the sandbox deployment's secret environment under
   `COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID`, `COOKBOOK_SANDBOX_PAYPAL_SECRET`, and
   `COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID`. Follow the remaining configuration in
   [the sandbox handoff](cookbook-preorder-sandbox.md). The existing prototype
   still requires its PostgreSQL test database; replacing it with RANDY SQLite
   is unfinished.
6. After the sandbox checkout and database are ready, use only the sandbox
   buyer and seller to exercise payment, cancellation, failure, webhook retry,
   and reconciliation. Inspect the sandbox webhook event dashboard and record
   results without logging secrets or personal data. No such real sandbox
   transaction has yet been verified.

PayPal documentation: [sandbox accounts](https://developer.paypal.com/sandbox-testing/accounts),
[REST setup](https://developer.paypal.com/api/get-started/), and
[webhook event dashboard](https://developer.paypal.com/api/rest/webhooks/events-dashboard/).
