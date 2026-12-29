# Run BetterReads

Day-to-day care of a BetterReads server that's [already installed](install.md). Run the commands on
the server, from the folder you downloaded BetterReads to.

| To | Run |
| --- | --- |
| See whether it's running | `sudo docker compose ps` |
| Read the log | `sudo docker compose logs --tail 50 betterreads` |
| Restart | `sudo docker compose restart` |
| Stop, keeping all data | `sudo docker compose stop` |
| Start again, or apply a change to `.env` | `sudo docker compose up -d` |
| See the address it's open at | `tailscale serve status` |

BetterReads doesn't log which pages readers open or what they search for.

## Update

```sh
git pull
sudo docker compose up -d --build
```

Accounts and shelves are kept. If an update changes the database, BetterReads first saves a copy of it
beside the original, named `betterreads-version-N.db`.

## Invite people

Tap **You**, then **Invite someone**, and send the link to one person. It works once, for 7 days. Only
the owner sees this button.

You can also make a link on the server. This prints the `/join/…` part, which goes after your address:

```sh
sudo docker compose exec betterreads python -m betterreads.web invite
```

Someone who isn't on your Tailscale network can open the link only if you use
[Funnel](install.md#4-open-it-to-your-phone).

## Reset a password

This prints a new password and signs the reader out everywhere. Use their username, not the name other
readers see:

```sh
sudo docker compose exec betterreads python -m betterreads.web reset-password USERNAME
```

They can change it under **You** after signing in.

## Change who can reach it

Turn off what's on now, then start the one you want:

```sh
sudo tailscale funnel reset
sudo tailscale serve --bg 8000     # only your Tailscale network
```

```sh
sudo tailscale serve reset
sudo tailscale funnel --bg 8000    # anyone with the address
```

`reset` also turns off anything else this server shares through Tailscale Serve or Funnel.

## Refresh the search index

Open Library publishes new files each month. Refreshing adds books that are newer than your index:

```sh
sudo docker compose run -d --name betterreads-index betterreads \
  python -m betterreads.refresh /archive /data/search.db
```

Follow it with `sudo docker logs -f betterreads-index`, and run `sudo docker rm betterreads-index`
when it's done. If there's nothing new, it stops without changing anything. Searches keep using the
old index until the new one has passed its checks.

To do this automatically, run `sudo crontab -e` and add this line with the full path to your
BetterReads folder. It runs at 3:00 on the 10th of each month:

```
0 3 10 * * cd /path/to/BetterReads && docker compose run --rm -T betterreads python -m betterreads.refresh /archive /data/search.db >> /var/log/betterreads-index.log 2>&1
```

## Backups

With a [storage folder](install.md#2-choose-a-storage-folder), BetterReads saves a backup there each
day, in `backups/`, and keeps the last 14. Each one holds all accounts, shelves and reviews, and the
covers readers uploaded. **Without a storage folder, nothing is backed up.**

Check now and then that the newest one is recent:

```sh
ls -l /path/to/storage/betterreads/backups
```

The search index isn't in the backup, because it can be built again.

### Restore a backup

This puts everyone's library back to how it was on that day. What you have now is moved aside, not
deleted. Change the date in the second command to the backup you want:

```sh
sudo docker compose stop
sudo docker compose run --rm -e DAY=2026-12-31 betterreads sh -c '
  set -e
  zip=/archive/backups/betterreads-$DAY.zip
  python -m zipfile -t "$zip"
  old=/data/before-restore-$(date +%Y%m%d-%H%M%S)
  mkdir "$old"
  for item in betterreads.db betterreads.db-wal betterreads.db-shm uploads; do
    if [ -e "/data/$item" ]; then mv "/data/$item" "$old/"; fi
  done
  python -m zipfile -e "$zip" /data
  echo "Restored. The old files are in $old"'
sudo docker compose up -d
```

It checks the backup before it changes anything. If you don't see "Restored", start BetterReads again
with the last command and look at the error.

### Move to another server

Copy the newest backup off the old server and stop BetterReads there. Follow
[Install BetterReads](install.md) on the new one up to step 3, put the backup in the new storage
folder's `backups/`, and restore it as above. Then carry on from step 4. Everyone keeps their
username and password.

## Settings

Settings go in a file called `.env` in the BetterReads folder, one per line. All are optional. Run
`sudo docker compose up -d` after a change.

| Setting | What it does |
| --- | --- |
| `BETTERREADS_ARCHIVE` | Full path of the [storage folder](install.md#2-choose-a-storage-folder). |
| `BETTERREADS_UID` | Number of the user who owns the storage folder. The default is 1000. To change it later, see [below](#the-log-says-readonly-database). |
| `BETTERREADS_CONTACT` | An email or web address that's sent to Open Library with each lookup. In return it allows faster lookups. Leave it out to send nothing about yourself. |

## When something goes wrong

Start with the log: `sudo docker compose logs --tail 50 betterreads`.

### The log says "The archive is offline"

If you haven't set up a storage folder, this is expected. Otherwise, BetterReads can't see the
`.betterreads` file in it. Check that the NAS is mounted:

```sh
ls -a /path/to/storage/betterreads
```

If the file isn't listed, mount the NAS. If it is, the NAS may have been mounted after BetterReads
started. Either way, then run `sudo docker compose restart`. The app keeps working while the folder is
offline, but backups wait.

### The log says "The backup failed" with "Permission denied"

BetterReads runs as a different user from the folder's owner. Compare the number from
`stat -c %u /path/to/storage/betterreads` with `BETTERREADS_UID` in `.env`, and change the setting as
described next.

### The log says "readonly database"

This happens when `BETTERREADS_UID` changes after the first start, because the data still belongs to
the old user. Set the number you want in `.env`, then hand the data over, with the same number in place
of `1001`:

```sh
sudo docker compose build
sudo docker compose stop
sudo docker run --rm -v betterreads_data:/data python:3.13-slim chown -R 1001 /data
sudo docker compose up -d
```

### The phone can't open the address

1. On the server, run `curl -i http://127.0.0.1:8000/healthz`. If the first line doesn't end in
   `200 OK`, the problem is BetterReads, so look at its log.
2. Run `tailscale serve status`. It should list your address and `http://127.0.0.1:8000`.
3. If it says "tailnet only", the phone needs Tailscale turned on. To open it to other phones, use
   [Funnel](#change-who-can-reach-it).

The server's IP address with `:8000` doesn't work from other devices. That's on purpose.

### The first invite link has expired

If nobody has an account yet, run `sudo docker compose exec betterreads python -m betterreads.web invite`.
It prints a link that makes the owner's account.

### The library is suddenly empty

The BetterReads folder was probably renamed or downloaded again under another name. Docker names the
data after the folder. Run `sudo docker volume ls` to see the names, stop this copy with
`sudo docker compose down`, and give the folder its old name back.

## Uninstall

This stops BetterReads and closes its address, but keeps the data:

```sh
sudo docker compose down
sudo tailscale funnel reset
sudo tailscale serve reset
```

To also delete every account, shelf and review on the server, run `sudo docker compose down -v`.
**This can't be undone.** Backups in a storage folder you set are not deleted.
