# SAP Business One (Service Layer)

This server reads data from the SAP Business One
[Service Layer](https://help.sap.com/docs/SAP_BUSINESS_ONE) (OData). It is
read-only: every tool is one `GET` request.

## Authentication

The connection uses Nango's built-in `sap-business-one` provider
(`auth_mode: TWO_STEP`). Nango Connect asks for:

| Field | Where | Notes |
| --- | --- | --- |
| Service Layer URL | `connection_config.domain` | Host, port and base path, without `https://`, e.g. `my-server.com:50000/b1s/v1` |
| Skip certificate verification | `connection_config.allowSelfSignedCert` | Optional, `'false'` by default. Set `'true'` only for a self-signed certificate |
| Company Database Name | `connection_config.companyDb` | e.g. `SBODEMOUS` |
| Database Instance | `connection_config.dbInstance` | Optional |
| Username / Password | `credentials.userName` / `credentials.password` | An SAP Business One user |

Nango posts these to `https://<Service Layer URL>/Login`, keeps the
`B1SESSION` session cookie, renews it before it expires and adds it to every
request made through the Nango proxy. This server only calls the proxy
(`$NANGO_HOST/proxy/<entity set>` with `Provider-Config-Key: sap-business-one`
and the connection ID), so it never sees the SAP password or the session.

The server runs only with `ENVIRONMENT=nango` and needs `NANGO_SECRET_KEY`
(and `NANGO_HOST` for a self-hosted Nango).

The Service Layer must be reachable from Nango. A server on a private network
needs a public endpoint or a tunnel.

## Tools

- `list_business_partners`: customers, suppliers or leads; search on code or name.
- `get_business_partner`: one partner by `CardCode`.
- `list_documents`: marketing documents by type (`ap_invoice`, `ar_invoice`,
  `purchase_order`, `sales_order`, credit notes, down payments, deliveries,
  goods receipt POs, quotations, purchase requests), newest first; filter by
  partner, open/closed status, `DocDate` range or `NumAtCard`.
- `get_document`: one document by `DocEntry`, with its lines.
- `query_entities`: any entity set with `$select`, `$filter` and `$orderby`.
- `get_entity`: one record of any entity set by key.

List tools return `{ "value": [...], "has_more": bool, "next_skip": int|null }`.
Pass `next_skip` as `skip` to read the next page. `top` is 1 to 100 (default
20).
