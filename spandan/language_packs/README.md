# Reviewed language packs (v8.6)

`<code>.json` here replaces the built-in word lists of one language in `spandan/languages.py` (numbers, months,
markers, first person, roles, romanised words, police terms). Files are written by
`python bench/review_kit.py import-words --language <code> --sheet <reviewed sheet> --write` after a native-speaker
review, then the review is recorded with `python bench/learn.py review-language` and applied with
`python -m spandan.learning apply`. The review names the pack digest, so editing a file here voids its review.
No file here yet: every pack is still a draft.
