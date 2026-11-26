# Monitor the Linux pilot

## Check the public health endpoint

`GET /healthz` returns HTTP 200 with the running release version, for example `{"status": "ok", "version": "pilot-7.2"}`. It checks that the application can serve requests through the tunnel. It reads no workspace, creates no account and uses no AI or external service. The origin still validates the Host header.

1. Keep the signed-in Access application on the pilot hostname. Add a separate self-hosted Access application for the same hostname with the specific path `/healthz`. Give that path a **Bypass → Everyone** policy. Leave the hostname-wide application on its pilot-email allowlist. [Cloudflare public endpoint configuration](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/common-policies/) · [Path precedence](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/app-paths/)
2. In a signed-out browser, verify that the health URL returns JSON and that the home page and `/api/privacy` require sign-in.
3. In UptimeRobot, add a free Keyword monitor for `https://PILOT_HOST/healthz`. Select a five-minute interval, alert when the response lacks `"status": "ok"`, and choose the pilot operator’s alert contact. Checking the response text also catches an accidental redirect to the sign-in page. Test the notification on a staging hostname. [UptimeRobot free monitors](https://help.uptimerobot.com/en/articles/11604710-who-should-use-uptimerobot-s-free-plan)

## Alert on server errors

Each completed HTTP response writes a JSON line to the service journal. It contains the UTC timestamp, method, route template, status, duration in milliseconds and pseudonymous workspace hash. Requests without an authenticated workspace have a null hash. URL parameters, project IDs, filenames, IP addresses, email addresses, credentials and request bodies are excluded. Unknown routes use `unmatched`.

The checker reads these records from standard input. It prints an alert and exits 1 when more than the chosen number of 5xx responses occurred during the preceding ten minutes. The default limit is five. For a one-time check on the VM, run:

```sh
sudo journalctl -u evolab.service --since '10 minutes ago' --no-pager --output=cat | /usr/bin/python3 /opt/evolab/scripts/check_http_errors.py --threshold 5
```

To deliver the alert, configure the VM's local mail relay and verify delivery to the operator. Install the following in `/etc/cron.d/evolab-http-monitor` with the release path and a monitored address. Cron sends the checker’s output when the limit is exceeded. It checks every five minutes and alerts again while the breach persists.

```cron
SHELL=/bin/bash
MAILTO=REPLACE_WITH_OPERATOR_ADDRESS
*/5 * * * * root set -o pipefail; /usr/bin/journalctl -q -u evolab.service --since '10 minutes ago' --no-pager --output=cat | /usr/bin/python3 /opt/evolab/scripts/check_http_errors.py --threshold 5
```

The mail contains only the count, window and limit. Test the relay and log-based alert on staging before admitting pilot users.

## Retain access logs for up to 14 days

Restrict journal access to operators. On the dedicated VM, place the following in `/etc/systemd/journald.conf.d/evolab-retention.conf`. The retention margin allows for file rotation. Apply it with `sudo systemctl restart systemd-journald`. Rotate and vacuum existing archives with `sudo journalctl --rotate --vacuum-time=12days`. Check the oldest retained EvoLab event and any configured log forwarder when verifying the 14-day target. Record separate Cloudflare Access log settings in the pilot notice. [Linux deployment](deploy-cloudflare.md)

```ini
[Journal]
MaxFileSec=1day
MaxRetentionSec=12day
```
