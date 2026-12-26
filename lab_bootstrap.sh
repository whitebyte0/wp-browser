#!/bin/sh
# Runs INSIDE the wordpress:cli sidecar container (POSIX sh - host OS irrelevant).
# Installs WP, creates admin + subscriber, activates the plugin.
# Usage: docker compose run --rm cli sh /bootstrap.sh <slug> <port>
set -eu
SLUG="${1:?plugin slug required}"
# Each instance is published on its own random host port. Installing with the
# wrong URL leaves siteurl/home pointing at a port nothing listens on, and
# WordPress canonical-redirects the browser straight off the site.
PORT="${2:-8080}"
SITE_URL="http://localhost:${PORT}"

echo "== waiting for web server"
i=0
while [ $i -lt 60 ]; do
  if wp core is-installed --allow-root 2>/dev/null; then break; fi
  sleep 2; i=$((i + 1))
done

if ! wp core is-installed --allow-root 2>/dev/null; then
  echo "== installing WordPress at ${SITE_URL}"
  wp core install --url="$SITE_URL" --title=wp-browser-lab \
    --admin_user=admin --admin_password=admin123 --admin_email=admin@example.test \
    --skip-email --allow-root
else
  # Re-point an instance that was provisioned before the port was passed in.
  wp option update home "$SITE_URL" --allow-root >/dev/null 2>&1 || true
  wp option update siteurl "$SITE_URL" --allow-root >/dev/null 2>&1 || true
fi

echo "== ensuring users"
wp user get labsub --allow-root >/dev/null 2>&1 || \
  wp user create labsub sub@example.test --role=subscriber --user_pass=sub123 --allow-root

echo "== activating plugin: $SLUG"
wp plugin activate "$SLUG" --allow-root || \
  echo "(activation failed - check plugin requirements or rw mount)"

wp plugin list --allow-root
echo "== bootstrap done"
