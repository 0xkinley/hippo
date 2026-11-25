# Run an EvoLab pilot behind Cloudflare Access

Use a dedicated machine or service account, a domain managed in Cloudflare, and a new workspace for the pilot. Pilot users may work with synthetic projects and public sources. Clinical Analyse reads CSV and XLSX in the browser and posts suppressed results. Observed chart review requires an eligible locked protocol and attestation. Hosted lab file uploads remain closed. Keep confidential text out of project descriptions and drafts. At startup, the server removes legacy clinical row snapshots from all workspaces and retains eligible historical analyses as suppressed aggregate archives. See the [migration review](reviews/milestone-6.md).

## Install the web service

1. Install Python 3.12 or 3.13 and `cloudflared` on the service host. The release build also needs Node.js and tar to prepare the browser runtime. [Cloudflare Tunnel installation](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)
2. Place the reviewed EvoLab release in a directory owned by the service account. Run the following commands in that directory.

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python scripts/fetch_pyodide.py
   ```

   Run the fetch step for each release before starting or restarting the service. It verifies the browser runtime against the SHA-256 manifest in Git and installs it under `evolab/ui/vendor/pyodide/0.29.4/`. When building on another machine, include that generated directory in the release artifact and run `.venv/bin/python scripts/fetch_pyodide.py --verify-only` on the service host. The deployed dashboard serves those assets from its own origin. [Offline build and version details](pyodide.md)

3. Start with AI turned off. To enable an AI provider, follow the [provider settings](ai-provider.md).
4. Before setting up Cloudflare, start EvoLab against an empty workspace you can discard. Open the local address and walk through the synthetic project.

   ```sh
   .venv/bin/python -m evolab --root /path/to/evolab-pilot-smoke serve --port 8765
   ```

## Prepare the application and email sign-in

1. Choose one pilot hostname, such as `evolab.example.org`. In Cloudflare Zero Trust, open **Access controls → Applications**, add a **Self-hosted** application, and enter that exact hostname. Add the **One-time PIN** identity provider if it is missing. [Self-hosted applications](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) · [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)
2. Make an **Allow** policy that lists the individual tester email addresses. Require the **One-time PIN** login method when the pilot uses email sign-in. Avoid broad bypass rules. Copy the team's **cloudflareaccess.com** domain and the application's **Application Audience** tag from the application settings. [Access policy examples](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/common-policies/)
3. Create an environment file outside the repository. Replace the example hostname, issuer and audience below with your own. On Linux the service in the next section reads `/etc/evolab/pilot.env`. Limit the file and data directory to the service account and administrators.

   ```ini
   EVOLAB_ROOT=/var/lib/evolab
   EVOLAB_ALLOWED_HOSTS=evolab.example.org
   EVOLAB_TRUST_CF_ACCESS=1
   EVOLAB_CF_ACCESS_TEAM_DOMAIN=https://your-team.cloudflareaccess.com
   EVOLAB_CF_ACCESS_AUD=REPLACE_WITH_THE_APPLICATION_AUDIENCE_TAG
   EVOLAB_AI_PROVIDER=off
   EVOLAB_UPLOAD_MAX_BYTES=67108864
   EVOLAB_STORAGE_MAX_BYTES=536870912
   EVOLAB_REQUESTS_PER_MINUTE=20
   ```

   `EVOLAB_UPLOAD_MAX_BYTES` caps incoming request bodies. `EVOLAB_STORAGE_MAX_BYTES` caps stored workspace bytes per user. `EVOLAB_REQUESTS_PER_MINUTE` applies to AI, public data lookup and other metered actions per user. Leave larger quotas for the machine owner to approve. The defaults shown here are appropriate for a small test pilot.

   EvoLab listens on `127.0.0.1`. It validates every Access assertion against the configured issuer, application audience and Cloudflare public signing keys. It uses the signed email claim to select a separate workspace. Mutations require a matching HTTPS origin. Keep the actual public Host header when forwarding requests, and keep authenticated data out of proxy caches. [Cloudflare Access JWT validation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)

## Run EvoLab as a service

### Linux with systemd

Create a dedicated, unprivileged `evolab` service account. Give it read access to the application and write access to `EVOLAB_ROOT`. In `/etc/systemd/system/evolab.service`, adjust the working directory and Python path to your installation.

```ini
[Unit]
Description=EvoLab pilot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=evolab
Group=evolab
WorkingDirectory=/opt/evolab
EnvironmentFile=/etc/evolab/pilot.env
ExecStart=/opt/evolab/.venv/bin/python -m evolab serve --port 8765
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now evolab
sudo systemctl status evolab
```

### macOS with launchd

Save a launch agent as `~/Library/LaunchAgents/org.evolab.pilot.plist`. Replace `/Users/pilot` with the service account's home directory. Use the same Access and AI provider settings as above. Inject credentials through the service environment. Omitted quota settings use the defaults.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "https://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>org.evolab.pilot</string>
  <key>WorkingDirectory</key><string>/Users/pilot/evolab</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/pilot/evolab/.venv/bin/python</string>
    <string>-m</string><string>evolab</string><string>serve</string>
    <string>--port</string><string>8765</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>EVOLAB_ROOT</key><string>/Users/pilot/evolab-data</string>
    <key>EVOLAB_ALLOWED_HOSTS</key><string>evolab.example.org</string>
    <key>EVOLAB_TRUST_CF_ACCESS</key><string>1</string>
    <key>EVOLAB_CF_ACCESS_TEAM_DOMAIN</key><string>https://your-team.cloudflareaccess.com</string>
    <key>EVOLAB_CF_ACCESS_AUD</key><string>REPLACE_WITH_THE_APPLICATION_AUDIENCE_TAG</string>
    <key>EVOLAB_AI_PROVIDER</key><string>off</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>Umask</key><integer>63</integer>
</dict>
</plist>
```

```sh
plutil -lint ~/Library/LaunchAgents/org.evolab.pilot.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/org.evolab.pilot.plist
launchctl print "gui/$(id -u)/org.evolab.pilot"
```

This agent starts when the account logs in. For a boot-time machine, use an administrator-managed launch daemon with an explicit unprivileged user and equivalent settings.

## Connect the Cloudflare Tunnel

1. Log in with the Cloudflare account that controls the pilot domain and create a named, locally managed tunnel.

   ```sh
   cloudflared tunnel login
   cloudflared tunnel create evolab-pilot
   ```

2. Save the configuration below as `~/.cloudflared/config.yml` for the account running the tunnel. Replace the UUID, credentials path, team name and audience tag. Keep the tunnel credentials file private and outside the repository.

   ```yaml
   tunnel: REPLACE_WITH_TUNNEL_UUID
   credentials-file: /absolute/path/to/tunnel-credentials.json
   ingress:
     - hostname: evolab.example.org
       service: http://127.0.0.1:8765
       originRequest:
         access:
           required: true
           teamName: your-team
           audTag:
             - REPLACE_WITH_THE_APPLICATION_AUDIENCE_TAG
     - service: http_status:404
   ```

3. Validate the route. Once the Access application and its allowed emails are in place, add the DNS route and start the named tunnel.

   ```sh
   cloudflared tunnel ingress validate
   cloudflared tunnel ingress rule https://evolab.example.org
   cloudflared tunnel route dns evolab-pilot evolab.example.org
   cloudflared tunnel run evolab-pilot
   ```

4. Stop the foreground tunnel and install the official service so it restarts automatically. Use the config path explicitly on Linux if running service installation with `sudo`. On macOS, a regular user can install a login agent with `cloudflared service install`. Leave public inbound ports closed. [Tunnel CLI setup](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/) · [Tunnel origin settings](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) · [Run Tunnel as a service](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/as-a-service/)

Before inviting the group, sign in separately with two allowed email addresses. Create a practice project with the first address. Check that the second address cannot list or open it, even with its project URL. Confirm that the privacy page reports the limits and that deleting the practice project or the test account does not affect the other account. Remove both disposable test projects afterwards. Add a tester by adding their exact email to the application policy and sending the pilot URL through your usual channel. Remove access in Cloudflare when they finish.

Quick Tunnels provide temporary routing and differ from the named Access application above. A quick tunnel does not exercise EvoLab's verification of the configured application's audience. If you separately decide to use one for infrastructure testing, run it against a disposable fixture service with no workspace data. Use the named tunnel for tester access. [Quick Tunnel documentation](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

## Backups, updates and feedback

- Back up the pilot's `EVOLAB_ROOT` directory, including the `users` subdirectory, with the service stopped or using a consistent filesystem snapshot. Encrypt backups, restrict access and test restores into a separate directory. Keep Access and tunnel credentials in the operator's secure configuration backup. Set a backup retention period and tell testers when a deletion ages out of backups.
- To update, stop EvoLab, take a backup, check out the reviewed release, and rerun the pinned requirements install in the existing virtual environment. Restart EvoLab and rerun the two-account isolation and practice-project checks before reopening invites.
- Feedback stays in each workspace. The machine operator can export it locally without an HTTP endpoint for testers to read other accounts' comments.

  ```sh
  .venv/bin/python - <<'PY' > pilot-feedback.json
  import json
  from pathlib import Path
  from evolab.hosting import export_feedback

  print(json.dumps(export_feedback(Path("/var/lib/evolab")), indent=2, ensure_ascii=False))
  PY
  ```

- Access signs users in. It does not make a hosted workspace appropriate for confidential data, clinical decisions or manuscript submission. Use the footer privacy and feedback links to remind testers what this pilot stores and how to remove their workspace data.
