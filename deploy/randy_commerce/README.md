# Isolated RANDY sandbox

This service is sandbox-only; PayPal's live API is not supported. The deployment uses `~/jsm-commerce-sandbox` on RANDY, with loopback Gunicorn on port 8799, a private environment file at `config/sandbox.env`, persistent SQLite under `data`, and hourly SQLite online backups under `backups`. The user systemd service and timer are installed from this directory. Enable lingering for reboot persistence. Backups are not a substitute for off-host backup; arrange and test off-host recovery before production.

The existing Funnel on port 443 proxies to the existing RANDY receiver. Its narrowly scoped `/jsm-commerce/` proxy forwards to this isolated loopback service; the Funnel configuration and existing root proxy are unchanged. The sandbox checkout is `https://randy.rove-vernier.ts.net/jsm-commerce/books/diabetic-diets-2027/preorder/`. Configure the sandbox PayPal webhook at `https://randy.rove-vernier.ts.net/jsm-commerce/paypal/cookbooks/webhook/` for `PAYMENT.CAPTURE.COMPLETED`. Only the webhook bypasses tester HTTP Basic authentication, and the existing checkout verifies its PayPal signature. Other routes are blocked except the sandbox checkout and static assets; administration is blocked on the public listener. The webhook currently returns 503 until sandbox PayPal credentials and webhook ID are configured.

The tester username and password are in the private environment file (`COMMERCE_TEST_USER` and `COMMERCE_TEST_PASSWORD`). Access them over SSH, not chat. In the same file configure `COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID`, `COOKBOOK_SANDBOX_PAYPAL_SECRET`, and `COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID` from a sandbox merchant app, then run `systemctl --user restart jsm-commerce-sandbox.service`. Use a separate sandbox buyer. Until those values are set the page renders but cannot start checkout. Do not place live credentials there.

Operational commands on RANDY:

```sh
systemctl --user status jsm-commerce-sandbox.service jsm-commerce-maintenance.timer
systemctl --user restart jsm-commerce-sandbox.service
systemctl --user start jsm-commerce-maintenance.service
journalctl --user -u jsm-commerce-sandbox.service -n 50 --no-pager
```

Before exposing this service publicly, check that anonymous checkout requests receive 401, administration and database paths receive 404, a tester can open the checkout over HTTPS, and the webhook is reachable. Do not log credentials or customer data. Backups contain customer information and must stay private. A genuine sandbox payment and verification of its webhook, email, refunds and recovery remain necessary. The existing mail outbox does not send real emails, and the tax policy, cumulative sales controls, fulfillment basis and production security remain incomplete.

Administration is bound separately to RANDY's loopback port 8800. From the owner's computer, run `ssh -L 8800:127.0.0.1:8800 randy`, keep that SSH session open, and visit `http://localhost:8800/admin/login`. The generated `ADMIN_USERNAME` and `ADMIN_PASSWORD` are in the same private environment file. Never expose port 8800 through Funnel. The public sandbox port blocks `/admin` entirely. The admin page has been checked against the isolated database, but no paid-order lifecycle has been verified.

The sandbox email worker uses the existing outbox and requires a separate private
`config/email.env`, loaded alongside `config/sandbox.env`. Configure
`COMMERCE_SMTP_HOST`, `COMMERCE_SMTP_PORT`, `COMMERCE_SMTP_USERNAME`,
`COMMERCE_SMTP_PASSWORD`, `COMMERCE_MAIL_FROM`, `COMMERCE_MAIL_REPLY_TO`, and
`COMMERCE_SANDBOX_INBOX`. The worker refuses to start without all of them. It
routes every sandbox message to that single explicitly authorized inbox; it
never uses the sandbox buyer's address as the recipient. Keep the file mode
0600 and never commit it. Authenticate the sender with the provider and check
SPF, DKIM and DMARC before activation.

Install and enable `jsm-commerce-email.service` only after configuring the
recipient and verifying the sender. `sent` records indicate SMTP acceptance,
not inbox receipt. Failures before submission retry with backoff. Interrupted
or ambiguous submission is marked `uncertain`; check the provider before an
operator retries it to avoid duplicates. The admin screen exposes outstanding
notifications and an explicit retry. The worker is sandbox-only; this does not
activate customer payments or production email.
