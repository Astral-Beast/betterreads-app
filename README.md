# BetterReads

A private, self-hosted alternative to Goodreads: no tracking, no email required.

Shelve, rate and review books from your phone. Book details and covers come from
[Open Library](https://openlibrary.org), fetched by your server, so readers' browsers never
contact another site.

<table>
  <tr>
    <td align="center" valign="top" width="33%"><img src="docs/images/reading.png" width="240" alt="The Reading page, with buttons for each shelf and two books in progress"><br>What you’re reading, and every shelf</td>
    <td align="center" valign="top" width="33%"><img src="docs/images/find.png" width="240" alt="Searching for “frankenstien shelly” finds Frankenstein by Mary Shelley"><br>Search that forgives typos</td>
    <td align="center" valign="top" width="33%"><img src="docs/images/shelves.png" width="240" alt="The Want to read shelf, with books grouped under Classics and Horror"><br>Shelves sorted by genre</td>
  </tr>
  <tr>
    <td align="center" valign="top" width="33%"><img src="docs/images/community.png" width="240" alt="The community log, with books being read now and a newly finished book with its stars and review"><br>What other readers here are up to</td>
    <td align="center" valign="top" width="33%"><img src="docs/images/year.png" width="240" alt="A year page, with books, pages, average rating, top genres and covers"><br>Your year in books</td>
    <td align="center" valign="top" width="33%"><img src="docs/images/share.png" width="240" alt="A preview of a review card with the cover, stars, finish date and review"><br>Reviews to send as a picture</td>
  </tr>
</table>

The readers and reviews in these pictures are made up.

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
