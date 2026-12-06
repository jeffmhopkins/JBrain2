#include "tls_trust.h"

#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#include "esp_crt_bundle.h"
#include "esp_log.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"

static const char *TAG = "tls";

/* Order is the point. The box's Caddy (Go) takes the first group the client lists that it
 * also accepts, so P-384 is what the box negotiates once it accepts P-384 (proxy-lan-conf.sh).
 * A server without it gets X25519 instead of a failure: a panel that cannot connect cannot
 * take the OTA that would fix it. P-521 is last only because under TLS 1.2 this list also
 * bounds the curves a server's certificate may use, and the bundle path must not lose any. */
static const uint16_t s_groups[] = {
    MBEDTLS_SSL_IANA_TLS_GROUP_SECP384R1,
    MBEDTLS_SSL_IANA_TLS_GROUP_X25519,
    MBEDTLS_SSL_IANA_TLS_GROUP_SECP256R1,
    MBEDTLS_SSL_IANA_TLS_GROUP_SECP521R1,
    MBEDTLS_SSL_IANA_TLS_GROUP_NONE,
};

/* Heap, not a static: the static DIRAM budget is measured on every build. */
static mbedtls_x509_crt *s_root;
static bool s_pinned;

void tls_trust_init(const char *ca_pem)
{
    s_pinned = ca_pem != NULL && ca_pem[0] != '\0';
    if (!s_pinned) return;
    s_root = calloc(1, sizeof(*s_root));
    if (s_root == NULL) return;
    mbedtls_x509_crt_init(s_root);
    /* The length counts the terminator: that is how mbedTLS tells PEM from DER. */
    int rc = mbedtls_x509_crt_parse(s_root, (const unsigned char *)ca_pem, strlen(ca_pem) + 1);
    if (rc != 0) {
        ESP_LOGE(TAG, "box root does not parse (-0x%04x)", (unsigned)-rc);
        mbedtls_x509_crt_free(s_root);
        free(s_root);
        s_root = NULL;
    }
}

static esp_err_t attach_box_root(void *conf)
{
    /* A pinned root that did not parse fails closed, as cert_pem did: never the bundle. */
    if (s_root == NULL) return ESP_FAIL;
    mbedtls_ssl_conf_groups(conf, s_groups);
    mbedtls_ssl_conf_ca_chain(conf, s_root, NULL);
    return ESP_OK;
}

static esp_err_t attach_bundle(void *conf)
{
    mbedtls_ssl_conf_groups(conf, s_groups);
    return esp_crt_bundle_attach(conf);
}

tls_attach_fn tls_trust_attach(void)
{
    return s_pinned ? attach_box_root : attach_bundle;
}
