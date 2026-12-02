#!/bin/sh
# Install or update the tape label agent on the machine the printer is plugged into (needs sudo there).
#   agent/install.sh ssh-host              install / update the program and service
#   agent/install.sh ssh-host .env         the same, and give it INVENTREE_URL and INVENTREE_TOKEN from that file
set -eu
host=${1:?usage: agent/install.sh ssh-host [env-file]}
here=$(dirname "$0")

# check the env file before touching the host: an empty one would replace a working token and stop the printer
vars=
if [ -n "${2:-}" ]; then
    [ -r "$2" ] || { echo "cannot read $2" >&2; exit 1; }
    vars=$(grep -E '^INVENTREE_(URL|TOKEN)=.+' "$2" || true)
    for k in INVENTREE_URL INVENTREE_TOKEN; do
        printf '%s\n' "$vars" | grep -q "^$k=" || { echo "$2 has no $k= line with a value; nothing was changed" >&2; exit 1; }
    done
fi

tar -C "$here" -cf - tape_agent.py invscan-tape.service | ssh "$host" '
set -eu
d=$(mktemp -d); tar -C "$d" -xf -
sudo install -D -m 755 "$d/tape_agent.py" /opt/invscan-print/tape_agent.py
sudo install -m 644 "$d/invscan-tape.service" /etc/systemd/system/invscan-tape.service
rm -r "$d"
sudo systemctl daemon-reload'

if [ -n "${2:-}" ]; then
    printf '%s\n' "$vars" | ssh "$host" 'sudo sh -c "umask 077; mkdir -p /etc/invscan-print; cat > /etc/invscan-print/env.new && mv /etc/invscan-print/env.new /etc/invscan-print/env"'
fi

ssh "$host" '
if sudo test -s /etc/invscan-print/env; then
    sudo systemctl enable --quiet invscan-tape && sudo systemctl restart invscan-tape && sleep 4
    sudo journalctl -u invscan-tape -n 4 --no-pager -o cat
else
    echo "installed, not started: no InvenTree token yet (run again with your .env file)"
fi'
