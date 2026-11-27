# Run the hosted pilot on an encrypted Linux VM

Use an Ubuntu 24.04 LTS VM with 2 vCPU, 4 GB RAM and encrypted storage. The hosted application runs on CPU with AI off by default. It needs no GPU or local model. Clinical rows stay in the researcher's browser. After the operator verifies the deployment and the researcher accepts the lab consent card, hippo can store confirmed lab measurements in the researcher's private workspace. Keep the original spreadsheets separately.

**TODO(owner)** Record the approved cloud provider, VM region, backup bucket region, privacy contact and incident contact before admitting researchers. Choose locations that meet the participating institutions' data rules, including replicas, managed snapshots and any enabled AI processing. Have the privacy page and pilot terms reviewed and replace their contact placeholders. [Privacy page](../evolab/ui/privacy.html) · [Pilot terms](../evolab/ui/terms.html)

## Prepare the host and release

1. Provision the VM with encrypted root, workspace and swap storage. Verify the actual volume settings in the provider console, including encryption of snapshots. Use the provider's authenticated out-of-band console for administration. Deny all inbound traffic in the cloud firewall/security group, including SSH, HTTP and HTTPS, for IPv4 and IPv6. Keep the VM firewall enabled with the same inbound policy. The tunnel initiates outbound connections. Permit its outbound DNS and tunnel traffic and the HTTPS services required by the release and backup jobs. [Cloudflare tunnel connectivity](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/) · [Ubuntu firewall](https://documentation.ubuntu.com/server/how-to/security/firewalls/)
2. From the provider console on a fresh VM, enable the host firewall and automatic security updates. Review existing firewall rules, test console recovery, and schedule security reboots. [Ubuntu automatic updates](https://documentation.ubuntu.com/server/how-to/software/automatic-updates/)

   ```sh
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw --force enable
   sudo ufw status verbose
   sudo apt-get update
   sudo apt-get install python3-venv unattended-upgrades age
   sudo dpkg-reconfigure -plow unattended-upgrades
   systemctl list-timers 'apt-daily*'
   ```

3. The full Python test suite needs both `age` and `age-keygen` on PATH. The Ubuntu `age` package supplies both. Install `cloudflared` from the official package source and AWS CLI v2 for the backup transport. Prepare an unprivileged service user and directories on the verified volume. `/etc/evolab` and its environment files are owned by root. [Cloudflare packages](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/) · [AWS CLI installation](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)

   ```sh
   sudo useradd --system --user-group --home-dir /var/lib/evolab --shell /usr/sbin/nologin evolab
   sudo install -d -m 0700 -o evolab -g evolab /var/lib/evolab
   sudo install -d -m 0700 -o root -g root /etc/evolab
   sudo install -m 0600 /dev/null /etc/evolab/env
   sudo install -m 0600 /dev/null /etc/evolab/backup.env
   ```

4. Install the reviewed source at `/opt/evolab`. As the release administrator, run the following there with Python 3.12 or 3.13, Node.js and tar. Give the service account read and execute access. Keep application files writable only by the release administrator. If building Pyodide elsewhere, include its generated vendor directory in the artifact and run the verification step on the VM. [Pinned browser runtime and offline build](pyodide.md)

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python scripts/fetch_pyodide.py
   .venv/bin/python scripts/fetch_pyodide.py --verify-only
   ```

## Configure sign-in and the application

Create a Cloudflare Access self-hosted application for the exact pilot hostname. Enable One-time PIN or the institution's approved identity provider and allow only named pilot accounts. Copy the team domain and the application's audience tag. Create a second, more-specific Access application for the public health probe as described in the monitoring guide. Keep the catch-all application on the named-account policy. [Self-hosted applications](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) · [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/) · [Monitoring](monitoring.md)

Edit `/etc/evolab/env` with `sudoedit`. Replace the example hostname, issuer and audience.

```ini
EVOLAB_ROOT=/var/lib/evolab
EVOLAB_ALLOWED_HOSTS=evolab.example.org
EVOLAB_TRUST_CF_ACCESS=1
EVOLAB_CF_ACCESS_TEAM_DOMAIN=https://your-team.cloudflareaccess.com
EVOLAB_CF_ACCESS_AUD=REPLACE_WITH_THE_APPLICATION_AUDIENCE_TAG
EVOLAB_AI_PROVIDER=off
EVOLAB_ENCRYPTED_LAB_STORAGE=0
EVOLAB_UPLOAD_MAX_BYTES=67108864
EVOLAB_STORAGE_MAX_BYTES=536870912
EVOLAB_REQUESTS_PER_MINUTE=20
```

The app uses the verified JWT email to select a private workspace. It validates issuer, audience and signature, and checks the HTTPS origin for changes. Keep the public Host header and disable edge caching for workspace data. The quotas above limit request size, per-user workspace storage and metered actions. Enable an external AI provider only after verifying institutional approval and the provider's effective retention settings. Keep credentials in the mode-0600 environment file. [Access token validation](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/) · [AI provider settings](ai-provider.md)

Create `/etc/systemd/system/evolab.service` with these settings.

```ini
[Unit]
Description=hippo pilot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=evolab
Group=evolab
WorkingDirectory=/opt/evolab
EnvironmentFile=/etc/evolab/env
Environment=MPLCONFIGDIR=/var/cache/evolab/matplotlib
CacheDirectory=evolab
ExecStart=/opt/evolab/.venv/bin/python -B -m evolab serve --port 8765
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/evolab

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now evolab.service
curl -fsS -H 'Host: evolab.example.org' http://127.0.0.1:8765/healthz
```

## Connect the outbound tunnel

On a trusted administration machine with the domain's Cloudflare account, run `cloudflared tunnel login`, then `cloudflared tunnel create evolab-pilot` and `cloudflared tunnel route dns evolab-pilot evolab.example.org`. Transfer only the tunnel-specific credentials JSON to the VM. Keep the account management certificate on the administration machine. Store the JSON privately in `/etc/cloudflared` and restrict access to the tunnel service. [Named tunnel setup](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/create-local-tunnel/)

For an existing Mac pilot, rehearse the Linux release on a staging hostname. During cutover, stop the old connector, remove the production route from the Mac demo, and switch the pilot DNS route to the new tunnel. Check the active connectors in Cloudflare before enabling private lab imports. Run hippo's web service as the sole writer of the live workspace so that the backup lock covers every change.

Save the following as `/etc/cloudflared/config.yml`. The first ingress rule matches the exact health path. All other paths on this hostname require the same Access audience at the connector and in hippo.

```yaml
tunnel: REPLACE_WITH_TUNNEL_UUID
credentials-file: /etc/cloudflared/evolab-pilot.json
ingress:
  - hostname: evolab.example.org
    path: ^/healthz$
    service: http://127.0.0.1:8765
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

```sh
sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress validate
sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress rule https://evolab.example.org/healthz
sudo cloudflared tunnel --config /etc/cloudflared/config.yml ingress rule https://evolab.example.org/api/privacy
sudo cloudflared --config /etc/cloudflared/config.yml service install
sudo systemctl enable --now cloudflared.service
```

Verify from a signed-out client that only the health probe returns application data and that `/` and `/api/privacy` require Access. Configure the uptime monitor, 5xx alert and journal retention. [Tunnel ingress rules](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/configuration-file/) · [Origin settings](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/) · [Monitoring and alerts](monitoring.md)

## Nightly encrypted backups and 14-day retention

1. Generate an age identity on a separate trusted recovery machine with `umask 077` and `age-keygen -o evolab-recovery.key`. Escrow the private identity in the owner's approved offline recovery store. Run `age-keygen -y evolab-recovery.key` to obtain the public recipient. Put only that public recipient on the VM. [age key management](https://github.com/FiloSottile/age)
2. Create a private, dedicated, **never-versioned** S3-compatible bucket in the approved region. Grant the backup identity the bucket-level versioning-status and listing operations and the object read, write and delete permissions it needs under `evolab-daily/`. Restrict recovery reads separately. Prefer temporary credentials scoped to the backup service. If the provider requires static credentials, place them only in the root-owned backup environment file. Avoid giving application features, individual researchers or the public access to the bucket.
3. Configure an **independent bucket lifecycle** for the prefix with object expiration at 14 days and incomplete multipart uploads aborted after one day. The backup script also prunes dated copies each run. Lifecycle continues if the timer or VM is offline. Keep only the latest 14 UTC calendar days, including today. Some providers queue physical deletion after lifecycle eligibility. Verify that the provider's removal schedule meets the published 14-day deadline and allow for its delay before collecting real data. Audit every replica, VM/disk snapshot, restore copy and provider recovery tier against the same deadline. Disable immutable/longer retention and automatic snapshots that cannot honor it. [S3 lifecycle expiration](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html)
4. Edit the existing mode-0600 `/etc/evolab/backup.env` using `sudoedit`. Set the public recipient and bucket name. For a compatible provider, supply its HTTPS endpoint. Standard AWS installations use the CLI's regional endpoint.

   ```ini
   EVOLAB_ROOT=/var/lib/evolab
   EVOLAB_BACKUP_RECIPIENT=age1_REPLACE_WITH_PUBLIC_RECIPIENT
   EVOLAB_BACKUP_BUCKET=REPLACE_WITH_BUCKET_NAME
   AWS_DEFAULT_REGION=REPLACE_WITH_BUCKET_REGION
   # AWS_ENDPOINT_URL=https://REPLACE_WITH_S3_COMPATIBLE_ENDPOINT
   ```

5. Install the checked-in service and timer and run a backup of the synthetic pilot workspace before admitting users.

   ```sh
   sudo install -m 0644 /opt/evolab/deploy/systemd/evolab-backup.{service,timer} /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl start evolab-backup.service
   sudo systemctl enable --now evolab-backup.timer
   systemctl list-timers evolab-backup.timer
   sudo journalctl -u evolab-backup.service --since today
   ```

The timer runs nightly at 02:00 UTC and catches up after downtime. The backup unit sets `HOME=/tmp` inside its private temporary directory. The snapshot excludes every `.aws/` directory, including those nested in account workspaces. The backup takes an exclusive workspace lock while creating and encrypting the snapshot, then sends ciphertext to `s3://BUCKET/evolab-daily/evolab-YYYY-MM-DD.tar.gz.age`. The snapshot covers account folders, projects and the ledger under `EVOLAB_ROOT`. Protect the deployment configuration and tunnel credentials in the owner's separate secret store. Monitor the last successful job, the newest object and expiry of the oldest copies. For an offline fixture only, `EVOLAB_BACKUP_LOCAL_DIR` selects a local ciphertext destination in place of the bucket.

## Monthly restore drill and disaster recovery

Rehearse before the pilot opens and once a month afterward. Use an isolated recovery VM with encrypted storage, read-only bucket access and no running tunnel. Place the release and the recovery identity there for the drill. Configure the recovery host's AWS CLI region and read-only credentials, plus the same HTTPS endpoint for a compatible provider. Choose a recent archive, an existing private parent directory, and a destination directory name that does not exist. The restore accepts a local ciphertext file or an S3 URI.

```sh
umask 077
export AGE_IDENTITY_FILE=/secure-recovery/evolab-recovery.key
export EVOLAB_BACKUP_BUCKET=REPLACE_WITH_BUCKET_NAME
cd /opt/evolab
scripts/restore.sh "s3://${EVOLAB_BACKUP_BUCKET}/evolab-daily/evolab-YYYY-MM-DD.tar.gz.age" /secure-recovery/drill-workspace
```

Before taking the drill snapshot, record the SHA-256 of a fixed synthetic project artifact and its relative path in a protected drill record separate from the backup. From the restored root, run `sha256sum --check /secure-recovery/drill-checksums.txt` against that record. Open the synthetic project in an isolated instance, verify its results and artifacts, and check that another synthetic account cannot open it. Record the archive date, checksum outcome, elapsed recovery time, operator and cleanup date. Erase the restored copy and remove the recovery identity from the drill machine.

An archive can contain accounts or projects deleted after its snapshot. Before returning restored data to service, keep the tunnel closed and reconcile all subsequent account and project deletions against an independently maintained, access-controlled deletion record. Remove the corresponding workspace files and account ledger entries, then verify absence. If later deletions cannot be established, keep the snapshot offline. Routine checks of the archive alone cannot establish this. Delete temporary recovery copies within the original retention deadline.

## Before inviting researchers

Verify the encrypted volume, signed Access, bucket expiry, successful backup and successful restore. Then change `EVOLAB_ENCRYPTED_LAB_STORAGE=1` in `/etc/evolab/env` and restart `evolab.service`. This flag is an operator attestation and enables hosted lab import on the signed Linux pilot.

Sign in with two disposable pilot accounts. Check first-upload consent with a synthetic lab file, account isolation through direct project URLs, export, and typed account deletion. Confirm the clinical practice workflow, `/privacy`, `/terms`, and **Where your data goes** through the actual tunnel. For a release update, back up the workspace, stop hippo, deploy and verify the reviewed artifact, restart it and repeat these checks. Manage invitations with the named-email Access policy. Only authorized operators can read cross-account feedback with the local `export-feedback` CLI.

## Demo only, no real data

A macOS launchd login agent can run local tutorials with synthetic records. Prepare the release as above and save this file as `~/Library/LaunchAgents/org.evolab.demo.plist`, replacing `/Users/pilot` with the dedicated demo account's home directory. Keep the workspace disposable.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "https://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>org.evolab.demo</string>
  <key>WorkingDirectory</key><string>/Users/pilot/evolab</string>
  <key>ProgramArguments</key><array><string>/Users/pilot/evolab/.venv/bin/python</string><string>-m</string><string>evolab</string><string>serve</string><string>--port</string><string>8765</string></array>
  <key>EnvironmentVariables</key><dict>
    <key>EVOLAB_ROOT</key><string>/Users/pilot/evolab-demo-data</string>
    <key>EVOLAB_AI_PROVIDER</key><string>off</string>
    <key>EVOLAB_ENCRYPTED_LAB_STORAGE</key><string>0</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>Umask</key><integer>63</integer>
</dict></plist>
```

```sh
plutil -lint ~/Library/LaunchAgents/org.evolab.demo.plist
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/org.evolab.demo.plist
launchctl print "gui/$(id -u)/org.evolab.demo"
```
