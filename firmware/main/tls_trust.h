#pragma once

#include "esp_err.h"

/* The one trust-and-key-exchange rule every TLS client on this panel uses (HTTP, the socket,
 * OTA). Hand the result to `crt_bundle_attach`: esp-tls calls it on each new connection's
 * mbedtls config, which is the only place a client can choose its key-exchange groups.
 *
 * Trust is unchanged: the box's own pinned root on the LAN, the public bundle otherwise,
 * never both. What it adds is P-384 key exchange offered first (NSA PQC advisory, December
 * 2026: 256-bit curves are the ones under suspicion, and this TLS stack has no ML-KEM).
 * X25519 and P-256 stay after it, so a server without P-384 still connects. */

/* Once, from app_main, before any task opens a connection: parses `ca_pem` (NULL or "" means
 * the public bundle) into the panel's own copy, so later cfg changes cannot move it. */
void tls_trust_init(const char *ca_pem);

typedef esp_err_t (*tls_attach_fn)(void *conf);

tls_attach_fn tls_trust_attach(void);
