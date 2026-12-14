# Isolated RANDY sandbox

This service is sandbox-only; PayPal's live API is not supported. The deployment uses `~/jsm-commerce-sandbox` on RANDY, with loopback Gunicorn on port 8799, a private environment file at `config/sandbox.env`, persistent SQLite under `data`, and hourly SQLite online backups under `backups`. The user systemd service and timer are installed from this directory. Enable lingering for reboot persistence. Backups are not a substitute for off-host backup; arrange and test off-host recovery before production.

The proposed separate Funnel listener is `https://randy.rove-vernier.ts.net:8443`; it is not active until the RANDY administrator grants the Tailscale operator access and the listener is created. Never reset or replace the existing 443 Funnel configuration. Set `SITE_DOMAIN` to the externally reachable origin. PayPal's simulator requires port 443. A narrow webhook route on the existing 443 listener is therefore required at `https://randy.rove-vernier.ts.net/paypal/cookbooks/webhook/` for `PAYMENT.CAPTURE.COMPLETED`; that route has not yet been created or verified. Only this webhook bypasses tester HTTP Basic authentication, and the existing checkout verifies its PayPal signature. Other public routes are blocked except the sandbox checkout and static assets; admin routes are blocked. The sandbox is not suitable for live customer data or payments.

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
