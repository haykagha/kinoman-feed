# Kinoman feed

New films for the Kinoman quiz app. Once a day a scheduled job runs `update_feed.py`, which asks
Wikidata (CC0) and the Wikimedia Pageviews API (CC0) for the films released in the last two years,
sorts them by how often their Wikipedia article is read, and writes `films.json`. The app downloads that file.

- `known.json` lists the ids of the films and actors the app already contains.
- Poster addresses in the feed point to images in English Wikipedia articles; those images are not free content.
