# Serving Foreman Infra Container Images

This guide covers configuring Foreman with the content/container feature to serve the container images for Foreman infrastructure deployment, so other machines can pull them from your server instead of the internet.

## Overview

When deploying Foreman and proxies in environments where we don't want them to consume container images (for deployment) directly from the internet, we can configure our Foreman server (that has the content/container feature enabled) to serve these images as a registry.

- **Proxy deployments** — a proxy can pull its images from its parent Foreman rather than from `quay.io`.
- **Hub and spoke** — a central Foreman serves the images to other Foreman servers it manages.

`foremanctl setup-infra-images`:

- Discovers the image set from the deployed `/etc/containers/systemd/*.image` quadlet units, so it always matches what this server actually runs.
- Creates a Product for those images and a container repository per image, using the live image reference and tag.
- Pushes images already present locally (air-gapped deployments) or syncs them from their upstream registry.
- Verifies every repository is published in the container registry catalog (`/v2/_catalog`).
- Prints the registry paths.

## Prerequisites

- A Foreman server deployed with the content/container feature (`foremanctl deploy` completed).
- Network access from the server to the upstream registries when images are synced. In an air-gapped deployment the images are already present locally and are pushed instead, so no upstream access is needed.
- Registry credentials **only if** an upstream registry requires authentication. The public `quay.io/foreman` images need none.

## What Gets Published

The published set is **derived from the deployed image units**, not from a second list:

| Quadlet unit     | Live image (example)                    | Repository              |
| ---------------- | --------------------------------------- | ----------------------- |
| `foreman.image`  | `quay.io/foreman/foreman:nightly`       | `foreman`               |
| `foreman-proxy.image` | `quay.io/foreman/foreman-proxy:nightly` | `foreman-proxy`    |
| `candlepin.image` | `quay.io/foreman/candlepin:foreman-nightly` | `candlepin`         |
| `pulp.image`     | `quay.io/foreman/pulp:foreman-nightly`  | `pulp`                  |
| `postgresql.image` | `quay.io/sclorg/postgresql-16-c10s:latest` | `postgresql-16-c10s` |
| `valkey.image`   | `quay.io/sclorg/valkey-8-c10s:latest`   | `valkey-8-c10s`         |

The exact set, tags, registries, and repository names follow the running deployment:

- `database: external` has no `postgresql.image`, so no PostgreSQL repository is created.
- Feature images (for example IoP) are published only when the feature is deployed.
- A downstream/vendor deployment publishes the vendor image references that its quadlet drop-ins report.
- The repository name is the last path component of the live image reference; the registry path and upstream name are derived from the same reference. Two references that share a last component can be disambiguated with `infra_images_repository_name_overrides`.

If the server must publish an image it does not run itself (for example, serving a different flavor), add it to `infra_images_extra` in `src/vars/infra-registry-images.yml`.

> **Downstream / vendor images:** vendors (for example, Red Hat Satellite) do not need a second image list. Their image configuration and quadlet drop-ins already define the references that the deployed units report. `src/vars/vendor/infra-registry-images.yml` is only needed for extra images or repository-name overrides.

## Usage

### Basic Usage

```bash
foremanctl setup-infra-images
```

This creates the `Foreman Infra Container Images` product in the default organization (`Default Organization`), publishes one repository per deployed image, and prints the resulting registry paths.

### Different Organization

```bash
foremanctl setup-infra-images \
  --organization "Acme_Corp"
```

### Authenticated Upstream Registry

Supply upstream registry credentials when a registry being synced requires authentication (for example, a Red Hat registry service account against `registry.redhat.io` in a downstream/vendor build). Both flags must be given together:

```bash
foremanctl setup-infra-images \
  --registry-username "12345678|myserviceaccount" \
  --registry-password "eyJhbGciOiJSUzUxMiJ9..."
```

The username and password are not persisted between runs.

### Parameters

| Parameter             | Required | Description                                                                 |
| --------------------- | -------- | --------------------------------------------------------------------------- |
| `--organization`      | No       | Organization to create the product in. Defaults to `Default Organization`.  |
| `--registry-username` | No\*     | Username for an authenticated upstream registry.                             |
| `--registry-password` | No\*     | Password for an authenticated upstream registry.                             |

\* `--registry-username` and `--registry-password` must be supplied together, or both omitted for public registries such as `quay.io`.

## Command Output

On success the command prints a summary similar to:

```text
==============================================
Foreman Infra Container Images Setup Complete
==============================================

Product: Foreman Infra Container Images
Repositories created: 6
  default_organization/foreman_infra_container_images/candlepin
  default_organization/foreman_infra_container_images/foreman
  default_organization/foreman_infra_container_images/foreman-proxy
  default_organization/foreman_infra_container_images/postgresql-16-c10s
  default_organization/foreman_infra_container_images/pulp
  default_organization/foreman_infra_container_images/valkey-8-c10s

The shared parent -- default_organization/foreman_infra_container_images -- is your
registry location for deployment.
```

The shared parent — `<org_label>/<product_label>` — is the registry path you configure as a registry mirror on the machine that pulls the images.

## Registry Path Format

The published paths follow Katello's default container `registry_name_pattern`:

```text
<org_label>/<product_label>/<repository_name>
```

`<org_label>` and `<product_label>` are the lowercased Foreman **labels** (not the display names). For the defaults, `Default Organization` / `Foreman Infra Container Images` resolves to:

```text
default_organization/foreman_infra_container_images
```

> **Note:** If your server has a customized `registry_name_pattern`, the paths could differ.

## Manual Verification

The command asserts that every repository is present in the container registry catalog before it finishes. To inspect the catalog yourself:

```bash
SERVER=foreman.example.com

curl --cacert /etc/pki/tls/certs/ca-bundle.crt \
  --user USERNAME \
  https://$SERVER/v2/_catalog | python3 -m json.tool
```

`curl` prompts for the password, so it does not end up in shell history or the process list. You should see the repositories under the product path, for example:

```text
default_organization/foreman_infra_container_images/candlepin
default_organization/foreman_infra_container_images/foreman
default_organization/foreman_infra_container_images/foreman-proxy
default_organization/foreman_infra_container_images/postgresql-16-c10s
default_organization/foreman_infra_container_images/pulp
default_organization/foreman_infra_container_images/valkey-8-c10s
```

## Using the Published Images

After running `setup-infra-images`, configure the reported registry path as a registry mirror on the machine that will pull the images. That machine — a proxy or another Foreman server — then redirects its image pulls to this server's registry at that path.

For each registry namespace the consumer pulls from (for example `quay.io/foreman` and `quay.io/sclorg`), add a `[[registry]]` block whose `location` is the shared parent printed above. The repository name is the final path component, so it matches the consumer's original image reference.
