# BetterReads

A private, self-hosted alternative to Goodreads: no tracking, no email required.

Shelve, rate and review books from your phone. Book details and covers come from
[Open Library](https://openlibrary.org), fetched by your server, so readers' browsers never
contact another site.

## Install and run it

You need a server with Docker, and Tailscale to reach it from your phone.

- [Install BetterReads](docs/install.md): from an empty server to an account on your phone.
- [Run BetterReads](docs/running.md): updates, invites, backups, the search index and fixing problems.

## Bring your Goodreads library

Export it from "Import and export" on Goodreads' website, then choose the file under You, Import from
Goodreads. Importing adds what's missing and never replaces what you entered here. Tags, private
notes and earlier re-reads aren't imported.

## Genres and the community log

Books are sorted into genres from Open Library's subjects. Where that's wrong, set the genre on the
book's page. Your choice changes only your own shelves.

Under Log, Community shows every reader here what the others are reading and what they finished in the
last three months. Ratings and reviews are shared unless their writer unticks
that on the book's page. Imported ones start out private and can be shared all at once under You.
Anyone can hide their own books from it under You.

To send a review to someone else, open the book and choose Share as a picture. The Share and Copy
buttons need an `https` address. Saving the picture works anywhere.

## Work on it

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest
python -m betterreads.web    # http://127.0.0.1:8000, with its data in ./data
```

The app is in `betterreads/web`.

## License

BetterReads is under the [MIT License](LICENSE). Its typeface, Literata, is under the
[SIL Open Font License](betterreads/web/static/literata-LICENSE.txt).
