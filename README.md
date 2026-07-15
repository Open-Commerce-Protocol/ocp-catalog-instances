# OCP Catalog — Instances

Reference and production-grade **applications** built on the Open Commerce
Protocol (OCP) Catalog: catalog nodes, provider apps, admin UIs, the MCP server
and skill gateway, demos, and deploy tooling.

This repo depends on the OCP **protocol packages**, which are published to npm and
maintained in the protocol repo:

- Protocol repo (specs, schemas, client, minimal examples, CLI):
  **[Open-Commerce-Protocol/OCP-Catalog](https://github.com/Open-Commerce-Protocol/OCP-Catalog)**
- Published packages consumed here (`^0.2.0`):
  [`@ocp-catalog/ocp-schema`](https://www.npmjs.com/package/@ocp-catalog/ocp-schema),
  [`@ocp-catalog/registration-schema`](https://www.npmjs.com/package/@ocp-catalog/registration-schema),
  [`@ocp-catalog/ocp-activity-schema`](https://www.npmjs.com/package/@ocp-catalog/ocp-activity-schema),
  [`@ocp-catalog/ocp-client`](https://www.npmjs.com/package/@ocp-catalog/ocp-client),
  [`@ocp-catalog/shared`](https://www.npmjs.com/package/@ocp-catalog/shared),
  [`@ocp-catalog/webmcp-adapter`](https://www.npmjs.com/package/@ocp-catalog/webmcp-adapter)

Internal packages (`catalog-core`, `*-db`, `config`, `auth-core`,
`ocp-activity-core`, …) live in this repo under `packages/` and are linked via
bun workspaces.

## Layout

- `apps/` — services and web apps (commerce/job catalog APIs, registration API,
  activity API, MCP server, admin UIs). `apps/examples/` — vendor integrations
  (Shopify, WooCommerce, Alimama, JD Union, PDD), demos, and the skill gateway.
- `packages/` — shared internal libraries (catalog/registration cores, DB
  packages, config, auth).
- `deploy/`, `docker-compose.yml`, `ecosystem.config.cjs` — runtime/deploy config.
- `docs/` — architecture, operations, and integration guides. Protocol specs live
  in the protocol repo under `docs/specs`.

## Develop

```bash
bun install          # resolves @ocp-catalog/* protocol packages from npm
bun run typecheck
bun test
bun run dev          # turbo dev across apps
```

Requires Bun 1.3+. Some integration tests need a local Postgres (see
`docker-compose.yml`).
