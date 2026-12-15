# Adopt the live DigitalOcean resources into the (empty) HCP Terraform state on
# the first CD run, so we don't need the old local tfstate. Once the first apply
# has imported them these blocks are no-ops and can be deleted.
import {
  to = digitalocean_droplet.app
  id = "625922535"
}

import {
  to = digitalocean_ssh_key.keys["job-board-github-actions.pub"]
  id = "61364432"
}

import {
  to = digitalocean_firewall.app
  id = "6cf60ff3-211e-4d84-b3b3-7d106319f024"
}

import {
  to = digitalocean_domain.main
  id = "job-board.xyz"
}

import {
  for_each = { "@" = "1901010896", www = "1901010895" }
  to       = digitalocean_record.a[each.key]
  id       = "job-board.xyz,${each.value}"
}

import {
  for_each = {
    eforward1 = "1901081038"
    eforward2 = "1901081041"
    eforward3 = "1901081042"
    eforward4 = "1901081039"
    eforward5 = "1901081036"
  }
  to = digitalocean_record.mx[each.key]
  id = "job-board.xyz,${each.value}"
}

import {
  to = digitalocean_record.spf
  id = "job-board.xyz,1901081037"
}
