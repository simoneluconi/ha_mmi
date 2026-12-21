#!/bin/sh
# Generate the throw-away test PKI used by tests/e2e.py (OpenSSL >= 3.4 for -not_before/-not_after).
#   root (EC P-256) -> intermediate (EC P-256) -> leaves:
#     leaf_ec      localhost, ECDSA, EXPIRED (2020)        must be accepted: no date checks
#     leaf_rsa     localhost, RSA 2048, NOT YET VALID (2099) must be accepted: no date checks
#     leaf_wrong   wrong.example                            must be rejected: hostname
#   other root -> other_leaf (localhost)                    must be rejected: unknown CA
# *_chain.pem = leaf + intermediate (what the server sends). pins.txt = SPKI SHA-256 (base64).
# These keys protect nothing; they are committed so the tests are reproducible.
set -eu
export MSYS_NO_PATHCONV=1 # Git Bash would rewrite "/CN=..." into a Windows path
D=$(cd "$(dirname "$0")/.." && pwd)/tests/certs
mkdir -p "$D"
cd "$D"
rm -f ./*.pem ./*.key ./*.csr ./*.ext ./*.srl pins.txt

printf 'basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n' > ca.ext
printf 'basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n' > int.ext
leaf_ext() {
    printf 'basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=%s\nauthorityKeyIdentifier=keyid\n' "$1" > "$2"
}
leaf_ext "DNS:localhost,DNS:ha.test,IP:127.0.0.1" localhost.ext  # ha.test: DNS client tests
leaf_ext "DNS:wrong.example" wrong.ext

ec() { openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null; }

ec ca.key
openssl req -new -key ca.key -subj "/CN=hamib test root" -out ca.csr
openssl x509 -req -in ca.csr -signkey ca.key -days 36500 -extfile ca.ext -out ca.pem 2>/dev/null

ec int.key
openssl req -new -key int.key -subj "/CN=hamib test intermediate" -out int.csr
openssl x509 -req -in int.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 36500 -extfile int.ext -out int.pem 2>/dev/null

ec leaf_ec.key
openssl req -new -key leaf_ec.key -subj "/CN=localhost" -out leaf_ec.csr
openssl x509 -req -in leaf_ec.csr -CA int.pem -CAkey int.key -CAcreateserial \
    -not_before 20200101000000Z -not_after 20200201000000Z -extfile localhost.ext -out leaf_ec.pem 2>/dev/null

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out leaf_rsa.key 2>/dev/null
openssl req -new -key leaf_rsa.key -subj "/CN=localhost" -out leaf_rsa.csr
openssl x509 -req -in leaf_rsa.csr -CA int.pem -CAkey int.key -CAcreateserial \
    -not_before 20990101000000Z -not_after 21000101000000Z -extfile localhost.ext -out leaf_rsa.pem 2>/dev/null

ec leaf_wrong.key
openssl req -new -key leaf_wrong.key -subj "/CN=wrong.example" -out leaf_wrong.csr
openssl x509 -req -in leaf_wrong.csr -CA int.pem -CAkey int.key -CAcreateserial -days 36500 \
    -extfile wrong.ext -out leaf_wrong.pem 2>/dev/null

ec other_ca.key
openssl req -new -key other_ca.key -subj "/CN=other root" -out other_ca.csr
openssl x509 -req -in other_ca.csr -signkey other_ca.key -days 36500 -extfile ca.ext -out other_ca.pem 2>/dev/null
ec other_leaf.key
openssl req -new -key other_leaf.key -subj "/CN=localhost" -out other_leaf.csr
openssl x509 -req -in other_leaf.csr -CA other_ca.pem -CAkey other_ca.key -CAcreateserial -days 36500 \
    -extfile localhost.ext -out other_leaf.pem 2>/dev/null

for l in leaf_ec leaf_rsa leaf_wrong; do cat $l.pem int.pem > ${l}_chain.pem; done
cp other_leaf.pem other_leaf_chain.pem

spki() { openssl x509 -in "$1" -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | openssl base64 -A; }
{
    echo "int=$(spki int.pem)"
    echo "leaf_ec=$(spki leaf_ec.pem)"
    echo "other=$(spki other_leaf.pem)"
} > pins.txt
rm -f ./*.csr ./*.ext ./*.srl
ls
