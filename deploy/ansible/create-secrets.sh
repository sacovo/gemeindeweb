#!/bin/sh
# Prints new strong secrets. Encrypt them right away, they never need to be on the disk in clear text:
#   ./create-secrets.sh | ansible-vault encrypt --output secrets.yml
set -eu
exec python3 -c '
import base64, secrets
strong = lambda: secrets.token_urlsafe(48)
print(f"""# See secrets.example.yml for what each value does.
secret_key: {strong()}
forms_key: {base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}
postgres_password: {strong()}
crowdsec_key: {strong()}
restic_password: {strong()}
restic_env: {{}}
email_password: ""
app_secret_env: {{}}""")'
