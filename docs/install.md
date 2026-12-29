# Install BetterReads

This sets up BetterReads on your own server and opens it on your phone. It takes about 15 minutes,
plus an hour or more in the background if you add the [search index](#6-build-the-search-index).

The steps are written for Ubuntu 24.04, over SSH. Once it's running, see
[Run BetterReads](running.md) for updates, backups and invites.

## What you need

- A server that stays on, with [Docker Engine and its Compose plugin](https://docs.docker.com/engine/install/ubuntu/).
- [Tailscale](https://tailscale.com/download/linux) on the server, signed in, so that phones can
  reach it over HTTPS.
- For backups and the search index, a folder with at least 25 GB free. A NAS mounted on the server is
  best. The index also needs a few GB free on the server's own disk while it builds.

Check that Docker and Tailscale work:

```sh
sudo docker compose version
sudo docker run --rm hello-world
tailscale status
```

## 1. Download BetterReads

Install Git with `sudo apt install git`, then download the app:

```sh
git clone https://github.com/Astral-Beast/betterreads-app.git BetterReads
cd BetterReads
```

**Run every later command from this folder, and don't rename it.** Docker names the stored data after
the folder, so a renamed folder starts with an empty library.

## 2. Choose a storage folder

BetterReads keeps two kinds of files:

| | Holds | Where |
| --- | --- | --- |
| Data | Accounts, shelves, reviews, uploaded covers and the search index | A Docker volume on the server's own disk |
| Storage folder | Nightly backups, full-size covers and the downloads for the search index | A folder you choose, such as one on a NAS |

**Without a storage folder there are no backups.** You can skip this step and come back to it. If you
have no NAS, use a folder on the server, but copy its `backups` folder to another device now and then.

Create the folder with an empty file called `.betterreads` in it, using your own path:

```sh
mkdir -p /path/to/storage/betterreads
touch /path/to/storage/betterreads/.betterreads
echo 'BETTERREADS_ARCHIVE=/path/to/storage/betterreads' >> .env
```

BetterReads uses the folder only while it can see that file. If the NAS isn't mounted, the file is
missing, so nothing fills the server's disk by mistake.

Now check who owns the folder:

```sh
stat -c %u /path/to/storage/betterreads
```

If it prints `1000`, go on. If it prints another number, BetterReads has to run as that user. Put the
number in place of `1001` here:

```sh
echo 'BETTERREADS_UID=1001' >> .env
```

If it prints `0`, the folder belongs to root. Give it to your own user with
`sudo chown "$(id -u)" /path/to/storage/betterreads`, then check again. A network share may refuse
that. Its owner is usually set by the `uid=` option it's mounted with.

## 3. Start it

```sh
sudo docker compose up -d --build
sudo docker compose logs betterreads
```

The log should contain a line like this:

```
Nobody has an account yet. Create yours at /join/AbC123…
```

Copy the `/join/…` part for step 5. If you set up a storage folder, the log also says
`Backed up to betterreads-….zip`.

BetterReads starts again by itself after a reboot.

## 4. Open it to your phone

BetterReads answers only on the server itself, and Tailscale passes phones on to it. Choose one:

| | Who can open it | Command |
| --- | --- | --- |
| **Serve** | Devices on your Tailscale network | `sudo tailscale serve --bg 8000` |
| **Funnel** | Anyone with the address, without Tailscale | `sudo tailscale funnel --bg 8000` |

Use Funnel if you'll invite people who aren't on your Tailscale network. They reach only BetterReads,
not your other devices. It does put the sign-in page on the public internet. Accounts need an invite,
and repeated failed sign-ins from one place are blocked for 15 minutes.

The first time, Tailscale may print a link to approve HTTPS or Funnel for your network. HTTPS adds the
server's Tailscale name to a [public list of certificates](https://tailscale.com/docs/how-to/set-up-https-certificates),
so rename the machine first if its name is private.

The command prints your address, such as `https://server.example.ts.net`. A new Funnel address can
take up to 10 minutes to work. Both choices stay on after a reboot.

## 5. Create your account

On your phone, open the address followed by the `/join/…` part from step 3, such as
`https://server.example.ts.net/join/AbC123…`. The link works once, within 7 days.

Save your password in a password manager, because there's no email to reset it with. This first
account is the owner, the only one that can invite people from the app.

To use BetterReads like an app, open it in the browser and choose **Add to Home Screen** from the
share or browser menu.

You can start adding books now. To bring your Goodreads library, see
[the README](../README.md#bring-your-goodreads-library).

## 6. Build the search index

Until this is done, searches go to Open Library, which needs exact spelling. The index lives on your
server, forgives typos and shows results as you type. It needs the storage folder from step 2.

```sh
sudo docker compose run -d --name betterreads-index betterreads \
  python -m betterreads.refresh /archive /data/search.db
```

Type `/archive` and `/data` exactly as shown. They're the names that BetterReads uses inside Docker.

This downloads about 19 GB, then builds for around half an hour using about 1 GB of memory. It runs in
the background, so you can sign out. To watch it, run this, and press Ctrl+C to stop watching:

```sh
sudo docker logs -f betterreads-index
```

BetterReads keeps working meanwhile and switches to the index as soon as it's ready. Then remove the
finished job:

```sh
sudo docker rm betterreads-index
```

If it stopped early, remove it the same way and run the first command again. Finished downloads are
kept, and a partial one carries on where it left off.

## Next

[Run BetterReads](running.md) covers updates, invites, backups, the monthly index refresh and what to
do when something goes wrong.
