#!/bin/bash
set -euo pipefail

name="devling dev"
keychain="$HOME/Library/Keychains/login.keychain-db"

has_identity() {
    security find-identity -v -p codesigning "$keychain" | grep -F "\"$name\"" >/dev/null
}

if has_identity; then
    exit 0
fi
if security find-certificate -c "$name" "$keychain" >/dev/null 2>&1; then
    echo "Check the private key and Code Signing trust for '$name' in Keychain Access." >&2
    exit 1
fi

umask 077
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

cat > cert.cnf <<EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $name
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
EOF

/usr/bin/openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 3650 \
    -config cert.cnf -keyout key.pem -out cert.pem
/usr/bin/openssl pkcs12 -export -inkey key.pem -in cert.pem -out identity.p12 -passout pass:temporary
security import identity.p12 -k "$keychain" -P temporary -T /usr/bin/codesign
security add-trusted-cert -r trustRoot -p codeSign -k "$keychain" cert.pem
has_identity
