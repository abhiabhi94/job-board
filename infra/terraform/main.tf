terraform {
  # State lives in HCP Terraform (free tier) so CD can plan/apply. The
  # workspace uses "Local" execution: runs happen in GitHub Actions, HCP only
  # stores state and holds the lock. Auth: TF_TOKEN_app_terraform_io.
  cloud {
    organization = "fitavatar"
    workspaces {
      name = "job-board"
    }
  }

  required_providers {
    digitalocean = {
      source  = "digitalocean/digitalocean"
      version = "~> 2.0"
    }
  }
}

# Token comes from the DIGITALOCEAN_TOKEN env var.
provider "digitalocean" {}

variable "domain" {
  default = "job-board.xyz"
}

variable "region" {
  default = "blr1"
}

variable "size" {
  default = "s-1vcpu-1gb"
}

# One DO account key per file in infra/ssh_keys, named after the file.
# Deleting a file removes the key from the account here and from the
# droplet on the next deploy (see the playbook).
resource "digitalocean_ssh_key" "keys" {
  for_each   = fileset("${path.module}/../ssh_keys", "*.pub")
  name       = trimsuffix(each.value, ".pub")
  public_key = file("${path.module}/../ssh_keys/${each.value}")
}

moved {
  from = digitalocean_ssh_key.deploy
  to   = digitalocean_ssh_key.keys["job-board-github-actions.pub"]
}

# Already in the DO account before Terraform managed keys. One-off: delete
# this block once an apply has imported it into state.
import {
  to = digitalocean_ssh_key.keys["krishna-mac.pub"]
  id = "44779867"
}

resource "digitalocean_droplet" "app" {
  name   = "job-board"
  image  = "ubuntu-24-04-x64"
  region = var.region
  size   = var.size
  # GitHub Actions key (private half is the SSH_PRIVATE_KEY secret) is the
  # only one set at creation; the first deploy installs the rest.
  ssh_keys = [digitalocean_ssh_key.keys["job-board-github-actions.pub"].id]
  backups  = false

  # ssh_keys only apply at creation; changing them would rebuild the droplet.
  # prevent_destroy makes any plan that would destroy/recreate it fail.
  lifecycle {
    ignore_changes  = [ssh_keys]
    prevent_destroy = true
  }
}

resource "digitalocean_firewall" "app" {
  name        = "job-board"
  droplet_ids = [digitalocean_droplet.app.id]

  dynamic "inbound_rule" {
    for_each = ["22", "80", "443"]
    content {
      protocol         = "tcp"
      port_range       = inbound_rule.value
      source_addresses = ["0.0.0.0/0", "::/0"]
    }
  }

  dynamic "outbound_rule" {
    for_each = ["tcp", "udp"]
    content {
      protocol              = outbound_rule.value
      port_range            = "1-65535"
      destination_addresses = ["0.0.0.0/0", "::/0"]
    }
  }

  outbound_rule {
    protocol              = "icmp"
    destination_addresses = ["0.0.0.0/0", "::/0"]
  }
}

resource "digitalocean_domain" "main" {
  name = var.domain

  lifecycle {
    prevent_destroy = true
  }
}

resource "digitalocean_record" "a" {
  for_each = toset(["@", "www"])
  domain   = digitalocean_domain.main.id
  type     = "A"
  name     = each.value
  value    = digitalocean_droplet.app.ipv4_address
  ttl      = 300

  lifecycle {
    prevent_destroy = true
  }
}

output "ip" {
  value = digitalocean_droplet.app.ipv4_address
}

# Namecheap email forwarding (e.g. admin@job-board.xyz), carried over from
# the Namecheap zone when nameservers moved to DigitalOcean.
resource "digitalocean_record" "mx" {
  for_each = { eforward1 = 10, eforward2 = 10, eforward3 = 10, eforward4 = 15, eforward5 = 20 }
  domain   = digitalocean_domain.main.id
  type     = "MX"
  name     = "@"
  value    = "${each.key}.registrar-servers.com."
  priority = each.value
  ttl      = 1800

  lifecycle {
    prevent_destroy = true
  }
}

resource "digitalocean_record" "spf" {
  domain = digitalocean_domain.main.id
  type   = "TXT"
  name   = "@"
  value  = "v=spf1 include:spf.efwd.registrar-servers.com ~all"
  ttl    = 1800

  lifecycle {
    prevent_destroy = true
  }
}
