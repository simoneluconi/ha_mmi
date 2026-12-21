/*
 * hamib: minimal mbedTLS 3.6 configuration (TLS client only).
 *
 * Selected with -DMBEDTLS_CONFIG_FILE='"hamib_mbedtls_config.h"' (a unique name on purpose:
 * build_info.h includes it with quotes, and "mbedtls_config.h" would resolve to mbedTLS's
 * own full default config next to build_info.h). net.c has a compile-time guard for this.
 *
 * What it covers: TLS 1.2 (ECDHE-ECDSA / ECDHE-RSA with AES-GCM or
 * ChaCha20-Poly1305) and TLS 1.3, X.509 chains from Let's Encrypt
 * (RSA 2048/4096, ECDSA P-256/P-384, SHA-256/384/512).
 *
 * MBEDTLS_HAVE_TIME_DATE is deliberately NOT defined. The head unit's wall
 * clock reads 1970, so certificate notBefore/notAfter checks would always
 * fail. Without HAVE_TIME_DATE mbedTLS skips them (x509_crt.c treats every
 * certificate as "not expired, not future"). The trade-off is documented in
 * README.md (Security notes).
 */
#ifndef HAMIB_MBEDTLS_CONFIG_H
#define HAMIB_MBEDTLS_CONFIG_H

/* ---- system ---- */
#define MBEDTLS_HAVE_ASM
#define MBEDTLS_HAVE_TIME            /* monotonic ms for TLS 1.3 ticket ages only */
/* #define MBEDTLS_HAVE_TIME_DATE       -- intentionally off, see above */
#define MBEDTLS_PLATFORM_C
#define MBEDTLS_DEPRECATED_REMOVED
#define MBEDTLS_ERROR_C              /* readable error strings in the log */

/* ---- RNG ---- */
#define MBEDTLS_ENTROPY_C            /* platform source: /dev/urandom (QNX: random service) */
#define MBEDTLS_CTR_DRBG_C

/* ---- symmetric / hashes ---- */
#define MBEDTLS_AES_C
#define MBEDTLS_GCM_C
#define MBEDTLS_CHACHA20_C
#define MBEDTLS_POLY1305_C
#define MBEDTLS_CHACHAPOLY_C
#define MBEDTLS_CIPHER_C
#define MBEDTLS_MD_C
#define MBEDTLS_SHA1_C               /* only for Sec-WebSocket-Accept; the default X.509
                                        profile still rejects SHA-1 signatures */
#define MBEDTLS_SHA224_C
#define MBEDTLS_SHA256_C
#define MBEDTLS_SHA384_C
#define MBEDTLS_SHA512_C
#define MBEDTLS_HKDF_C

/* ---- public key ---- */
#define MBEDTLS_BIGNUM_C
#define MBEDTLS_ECP_C
#define MBEDTLS_ECP_DP_SECP256R1_ENABLED
#define MBEDTLS_ECP_DP_SECP384R1_ENABLED
#define MBEDTLS_ECP_DP_CURVE25519_ENABLED
#define MBEDTLS_ECP_NIST_OPTIM
#define MBEDTLS_ECDH_C
#define MBEDTLS_ECDSA_C
#define MBEDTLS_RSA_C
#define MBEDTLS_PKCS1_V15
#define MBEDTLS_PKCS1_V21            /* RSA-PSS, required for RSA certs in TLS 1.3 */
#define MBEDTLS_GENPRIME             /* PSA RSA module needs it to link */
#define MBEDTLS_OID_C
#define MBEDTLS_ASN1_PARSE_C
#define MBEDTLS_ASN1_WRITE_C
#define MBEDTLS_PK_C
#define MBEDTLS_PK_PARSE_C
#define MBEDTLS_PEM_PARSE_C
#define MBEDTLS_BASE64_C

/* ---- X.509 ---- */
#define MBEDTLS_X509_USE_C
#define MBEDTLS_X509_CRT_PARSE_C
#define MBEDTLS_X509_RSASSA_PSS_SUPPORT    /* TLS 1.3 offers rsa_pss_rsae_* only with this:
                                              needed for RSA server certificates (LE R1x) */
#define MBEDTLS_X509_MAX_INTERMEDIATE_CA 4

/* ---- PSA core (TLS 1.3 in 3.6 runs its key schedule through PSA) ---- */
#define MBEDTLS_PSA_CRYPTO_C

/* ---- TLS ---- */
#define MBEDTLS_SSL_TLS_C
#define MBEDTLS_SSL_CLI_C
#define MBEDTLS_SSL_PROTO_TLS1_2
#define MBEDTLS_SSL_PROTO_TLS1_3
#define MBEDTLS_SSL_TLS1_3_COMPATIBILITY_MODE
#define MBEDTLS_SSL_TLS1_3_KEY_EXCHANGE_MODE_EPHEMERAL_ENABLED
#define MBEDTLS_KEY_EXCHANGE_ECDHE_ECDSA_ENABLED
#define MBEDTLS_KEY_EXCHANGE_ECDHE_RSA_ENABLED
#define MBEDTLS_SSL_SERVER_NAME_INDICATION
#define MBEDTLS_SSL_KEEP_PEER_CERTIFICATE  /* required by the TLS 1.3 code */
#define MBEDTLS_SSL_ENCRYPT_THEN_MAC
#define MBEDTLS_SSL_EXTENDED_MASTER_SECRET
#define MBEDTLS_SSL_SESSION_TICKETS        /* lets TLS 1.3 NewSessionTicket be parsed and dropped */

/* Records from the server can be up to 16 KB; ours are small. */
#define MBEDTLS_SSL_IN_CONTENT_LEN  16384
#define MBEDTLS_SSL_OUT_CONTENT_LEN 4096

#endif /* HAMIB_MBEDTLS_CONFIG_H */
