terraform {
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

variable "ssh_key_names" {
  description = "Existing DO SSH keys allowed to log in as root."
  default     = ["krishna-mac", "abhi-lenovo-ideapad-330"]
}

data "digitalocean_ssh_key" "keys" {
  for_each = toset(var.ssh_key_names)
  name     = each.value
}

resource "digitalocean_droplet" "app" {
  name     = "job-board"
  image    = "ubuntu-24-04-x64"
  region   = var.region
  size     = var.size
  ssh_keys = [for k in data.digitalocean_ssh_key.keys : k.id]
  backups  = false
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
}

resource "digitalocean_record" "a" {
  for_each = toset(["@", "www"])
  domain   = digitalocean_domain.main.id
  type     = "A"
  name     = each.value
  value    = digitalocean_droplet.app.ipv4_address
  ttl      = 300
}

output "ip" {
  value = digitalocean_droplet.app.ipv4_address
}
