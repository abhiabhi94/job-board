# Infrastructure

Automated deployment setup for the Job Board application using Ansible and GitHub Actions.

## Overview

This directory contains the complete infrastructure-as-code setup to deploy the job board application to a production server. The deployment includes:

- **Automated CI/CD** via GitHub Actions
- **Secure secret management** with Ansible Vault
- **Production-ready setup** with Nginx, SSL, and systemd service

## Structure

```
infra/
├── playbook.yml          # Main Ansible deployment playbook
├── hosts.yml             # Server inventory configuration
├── vault.yml             # Encrypted secrets (Ansible Vault)
├── .secrets.yml          # Plain secrets file (local only, never commit!)
└── templates/
    ├── env.j2             # Application environment variables
    ├── jobboard.service.j2 # Systemd service configuration
    └── nginx.conf.j2      # Nginx reverse proxy config
```

## Quick Start

### Initial Setup

1. **Create secrets file** (never commit this):
   ```bash
   cp .secrets.yml.example .secrets.yml
   # Edit with your actual values
   ```

2. **Set up GitHub secrets** in your repository:
   - `SSH_PRIVATE_KEY` - Private key for server access
   - `SERVER_HOST` - Your server's IP/hostname
   - `ANSIBLE_VAULT_PASSWORD` - Password for encrypting secrets
   - `DO_SECRETS_READ_TOKEN` - DigitalOcean token with only the `secret:read` scope, for the droplet (`DIGITALOCEAN_TOKEN` is Terraform's write token)

3. **Configure your server** in `hosts.yml`:
   ```yaml
   production:
     ansible_host: "your-server.com"
     ansible_user: "deploy"
   ```

### Deployment

**Automatic**: Push to `main` branch triggers deployment

**Manual**: Use GitHub Actions "Run workflow" button

**Local deployment**:
```bash
cd infra
ansible-playbook -i hosts.yml playbook.yml --vault-pass-file .vault-password
```

## What Gets Deployed

The playbook sets up a complete production environment:

1. **System packages** - Python, Nginx, Certbot, Git
2. **Application user** - Dedicated system user for security
3. **Python environment** - Virtual environment with dependencies
4. **Application service** - Systemd service for the Flask app
5. **Job scheduler** - Background scheduler for automated job fetching
6. **Reverse proxy** - Nginx with security headers and compression
7. **SSL certificate** - Automatic Let's Encrypt certificate
8. **Environment config** - Secure environment variables from vault

### Scheduler Management

The deployment automatically manages the job scheduler:

- **Before deployment**: Removes old scheduled jobs to prevent duplicates
- **After deployment**: Starts the scheduler with updated job definitions
- **Jobs run automatically** according to their cron schedules

## Secret Management

App secrets live in **DigitalOcean Secrets Manager**, in one secret named
`job-board` (region `blr1`). Its keys are the names the app reads:
`DATABASE_URL`, `SENTRY_DSN`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
`HIMALAYAS_API_KEY`, `WORK_AT_A_STARTUP_COOKIE`, `WORK_AT_A_STARTUP_CSRF_TOKEN`.
No secret is written to `.env`.

- **Token**: a DigitalOcean token with only the `secret:read` scope, in the
  `DO_SECRETS_READ_TOKEN` GitHub secret (environment `deployment`). The deploy
  workflow passes it to the playbook through the environment (set
  `DO_SECRETS_TOKEN` yourself to run the playbook locally), which stores it as an
  encrypted systemd credential, `/etc/credstore.encrypted/do_secrets_token`
  (encrypted with the host key in `/var/lib/systemd/credential.secret`).
- **At runtime**: both services load it with `LoadCredentialEncrypted=`; systemd
  decrypts it into the service's private `$CREDENTIALS_DIRECTORY`.
  `job_board/config.py` fetches the secret once per process and keeps it in
  memory. After changing a secret in DigitalOcean, restart the services:
  `systemctl restart jobboard jobboard-scheduler`.
- **At deploy time**: the playbook fetches the secret only to create the
  Postgres user and database. Migrations run through `job-board-run`, so the
  app's config loads the secrets like the services do.
- **Running commands by hand** on the droplet (as root): `job-board ...`
  (e.g. `job-board fetch -I remotive`) or `job-board-run <venv command>`
  (e.g. `job-board-run alembic current`). They run through `systemd-run` with
  the services' user, `.env` and credential.
- **Local development and tests**: there is no credential, so secrets are read
  from `.env` / `.test.env`.

## Key Features

- **Security**: Encrypted secrets, proper file permissions, security headers
- **Reliability**: Systemd service with auto-restart, health checks
- **Performance**: Nginx compression, proper caching headers
- **Maintenance**: Automated SSL renewal, system updates

## Troubleshooting

**Deployment fails**: Check GitHub Actions logs for detailed error messages

**App won't start**: SSH to server and check:
```bash
sudo systemctl status jobboard
sudo journalctl -u jobboard -f
```

**Nginx issues**: Check nginx logs:
```bash
sudo nginx -t  # Test config
sudo tail -f /var/log/nginx/error.log
```

**Secrets issues**: Re-encrypt vault if needed:
```bash
ansible-vault encrypt .secrets.yml --output vault.yml
```

## Server Requirements

- **OS**: Ubuntu 20.04+ (or Debian-based)
- **Access**: SSH key-based authentication
- **Privileges**: Sudo access for the deployment user
- **Ports**: 80, 443 open for web traffic

## Production Checklist

Before first deployment(should be automated in future as well):
- [ ] Server provisioned with SSH access
- [ ] GitHub secrets configured
- [ ] Domain DNS pointing to server
- [ ] Secrets file created and encrypted
- [ ] Firewall configured (ports 80, 443, 22)

## Terraform in CD

`infra/terraform/` runs in the **Deploy Job Board** workflow: pushes to `main`
run `terraform apply` before Ansible. PRs don't run Terraform (the `deployment`
environment only allows `main`), so run `terraform plan` locally to preview. State
lives in HCP Terraform (org `fitavatar`, workspace `job-board`, execution mode
**Local**). The droplet and DNS records have `prevent_destroy`, so a change that
would recreate them fails instead.

GitHub secrets (environment `deployment`):

- `TF_API_TOKEN` - HCP Terraform user or team token
- `DIGITALOCEAN_TOKEN` - DigitalOcean token with write scope

`imports.tf` adopts the existing resources on the first run, so the old local
`terraform.tfstate` isn't needed. After that run, delete `imports.tf`, plus the
`krishna-mac.pub` `import` block and the `moved` block in `main.tf`, and stop
applying from laptops (`terraform login` then `terraform init` to use the shared
state locally).
