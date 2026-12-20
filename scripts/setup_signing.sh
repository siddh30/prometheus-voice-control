#!/bin/sh
# One-time: create the local code-signing certificate "Voice Control Local Signing" in your login keychain.
#   scripts/setup_signing.sh
# Why: macOS ties Accessibility / Input Monitoring / Microphone grants to the app's signing identity. Without this
# certificate build_app.sh signs ad-hoc (a new hash every build), so every deploy loses those grants.
# The private key lives only in your keychain: this script writes it to a temp folder, imports it, and deletes it.
# Nothing here is ever committed. Idempotent: does nothing if the certificate already exists.
# Expect ONE macOS password prompt (to trust the certificate for code signing).
set -e
ID="Voice Control Local Signing"
KC="$HOME/Library/Keychains/login.keychain-db"

T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT

if security find-identity -v -p codesigning | grep -q "$ID"; then
  echo "ok: '$ID' exists and is trusted"; exit 0
fi
if security find-identity -p codesigning | grep -q "$ID"; then
  # Present but not trusted (imported without the trust step): trust the existing certificate, do not make a new one.
  echo "'$ID' exists but is not trusted; trusting it (macOS will ask for your password)..."
  security find-certificate -c "$ID" -p "$KC" > "$T/cert.pem"
  security add-trusted-cert -r trustRoot -p codeSign -k "$KC" "$T/cert.pem"
  if security find-identity -v -p codesigning | grep -q "$ID"; then echo "done: '$ID' is now trusted."; exit 0; fi
  echo "FAIL: still not trusted. In Keychain Access open '$ID' > Trust > Code Signing: Always Trust." >&2; exit 1
fi

PW="$(uuidgen)"
cat > "$T/ssl.cnf" <<CNF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $ID
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
CNF
# /usr/bin/openssl on purpose: Homebrew/conda OpenSSL 3 writes a .p12 that `security import` cannot read.
/usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$T/ssl.cnf" -keyout "$T/key.pem" -out "$T/cert.pem" 2> /dev/null
/usr/bin/openssl pkcs12 -export -inkey "$T/key.pem" -in "$T/cert.pem" -name "$ID" -passout "pass:$PW" -out "$T/id.p12"

security import "$T/id.p12" -k "$KC" -P "$PW" -T /usr/bin/codesign > /dev/null
echo "imported into the login keychain; trusting it for code signing (macOS will ask for your password)..."
security add-trusted-cert -r trustRoot -p codeSign -k "$KC" "$T/cert.pem"

if security find-identity -v -p codesigning | grep -q "$ID"; then
  echo "done: '$ID' is ready. The next deploy signs with it."
  echo "Grants you give Voice Control once (Accessibility, Input Monitoring, Microphone) now survive deploys."
else
  echo "FAIL: certificate imported but not listed as a signing identity. Open Keychain Access and check '$ID'." >&2; exit 1
fi
