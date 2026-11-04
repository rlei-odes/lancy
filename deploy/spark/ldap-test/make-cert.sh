#!/bin/sh
# Self-signed certificate for the test directory; $1 is the host name Lancy
# connects to. Lancy verifies it with LDAP_CA_FILE=certs/cert.pem.
set -eu
host=${1:?host name}
mkdir -p certs
openssl req -x509 -newkey rsa:3072 -nodes -days 365 -subj "/CN=$host" \
  -addext "subjectAltName=DNS:$host" -keyout certs/key.pem -out certs/cert.pem
chmod 644 certs/key.pem  # read by the container's user
